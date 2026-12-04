"""
Step 6b — Limpeza de originais após conversão WebP.

Separado de WebPConverter (Single Responsibility):
  - WebPConverter TRANSFORMA (PNG → WebP)
  - OriginalCleaner DELETA (remove PNG quando WebP existe e é válido)

NUNCA incluído no pipeline automático (pipeline_order=999).
Requer confirmação explícita do usuário mesmo quando chamado via CLI.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from emupipeline.core import verify
from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.processor import BaseProcessor
from emupipeline.core.registry import register
from emupipeline.core.step_interface import StepMeta
from emupipeline.core.trash import TrashError
from emupipeline.core.utils import is_valid_webp

if TYPE_CHECKING:
    from pathlib import Path


@register
class OriginalCleaner(BaseProcessor):
    meta = StepMeta(
        id="clean_originals",
        menu_number=14,
        label="Limpar originais convertidos (requer confirmação)",
        group="Imagens",
        description="Manda para a lixeira PNG/JPG que já têm um WebP que decodifica.",
        pipeline_order=999,  # NUNCA no pipeline automático
        destructive=True,
    )

    def __init__(
        self,
        mode: ExecutionMode = ExecutionMode.NORMAL,
        audit: AuditReport | None = None,
        confirmed: bool = False,
    ) -> None:
        """
        Args:
            confirmed: True quando o chamador já obteve a confirmação "DELETAR"
                (ex.: painel web). Sem isso, o step pede a confirmação no terminal.
        """
        super().__init__("OriginalCleaner", mode=mode, audit=audit)
        self._src_exts: set[str] = {".png", ".jpg", ".jpeg", ".bmp"}
        self._confirmed = confirmed

    def run(self, **kwargs: Any) -> None:  # noqa: C901, PLR0911, PLR0912 — função longa já existente; dividir pede testes por ramo (pendente)
        source_dir = self._resolve_dir(
            self.config.get("paths", "output_imgs"), "Diretório de imagens de saída"
        )
        if source_dir is None:
            return

        # Conta candidatos antes de pedir confirmação
        candidates = self._find_candidates(source_dir)
        if not candidates:
            self.logger.info("Nenhum original com WebP correspondente encontrado.")
            return

        self.logger.info(f"Encontrados {len(candidates)} arquivo(s) com WebP correspondente.")
        self.logger.info(f"Diretório: {source_dir}")
        if self.context.trash.delete_mode == "permanent":
            self.logger.warning("safety.delete_mode = permanent: esta operação é IRREVERSÍVEL.")
        else:
            self.logger.info("Os originais vão para a lixeira (emupipeline trash restore desfaz).")

        if self._mode == ExecutionMode.DRY_RUN:
            self.logger.info(f"[DRY-RUN] Deletaria {len(candidates)} arquivo(s).")
            return

        if self._mode == ExecutionMode.AUDIT:
            if not self._require_audit():
                return
            for orig, webp in candidates:
                self.audit.record(
                    step=self.name,
                    action="delete_original",
                    source=str(orig),
                    reason=f"WebP existe: {webp.name}",
                    would_delete=True,
                )
            return

        if self._confirmed:
            self.logger.info("Confirmação 'DELETAR' recebida do chamador.")
        else:
            import sys

            if not sys.stdin.isatty():
                self.logger.error("Confirmação requerida mas stdin não é um terminal. Abortando.")
                return
            confirm = input("\n  Digite 'DELETAR' para confirmar: ").strip()
            if confirm != "DELETAR":
                self.logger.warning("Operação cancelada.")
                return

        # D2: o original só sai depois que o WebP decodifica de verdade.
        if not verify.pillow_available():
            self.logger.error(f"{verify.PILLOW_MISSING}: sem ele não dá para conferir os WebP.")
            return
        for orig, webp in candidates:
            checked = verify.image(webp)
            if not checked:
                self.logger.warning(f"{orig.name} mantido: {webp.name} — {checked}")
                self.update_stat("invalid_webp")
                continue
            try:
                self.discard(orig, reason=f"convertido para {webp.name}")
                self.update_stat("deleted")
            except (OSError, TrashError) as exc:
                self.logger.error(f"Não foi possível descartar {orig.name}: {exc}")
                self.update_stat("error")

        stats = self.get_stats()
        self.logger.info(f"Deletados: {stats.get('deleted', 0)} | Erros: {stats.get('error', 0)}")

    def _find_candidates(self, directory: Path) -> list[tuple[Path, Path]]:
        """Retorna (original, webp) onde o WebP existe e é válido."""
        result: list[tuple[Path, Path]] = []
        for orig in directory.rglob("*"):
            if orig.suffix.lower() not in self._src_exts:
                continue
            webp = orig.with_suffix(".webp")
            if is_valid_webp(webp):
                result.append((orig, webp))
        return result

    def process_file(self, file_path: Path) -> str:  # noqa: PLR0911 — função longa já existente; dividir pede testes por ramo (pendente)
        """Deleta um original individualmente se WebP correspondente for válido."""
        if file_path.suffix.lower() not in self._src_exts:
            return "skipped_ext"
        webp = file_path.with_suffix(".webp")
        if not is_valid_webp(webp):
            return "no_webp"
        if self._mode == ExecutionMode.DRY_RUN:
            self.logger.debug(f"[DRY] deletaria {file_path.name}")
            return "dry_run"
        if self._mode == ExecutionMode.AUDIT:
            return self._audit_record(
                action="delete_original",
                source=str(file_path),
                reason=f"WebP existe: {webp.name}",
                would_delete=True,
            )
        # T5: apagar exige a confirmação do chamador, também por esta via.
        if not self._confirmed:
            self.logger.warning(f"Sem confirmação 'DELETAR': {file_path.name} mantido.")
            return "not_confirmed"
        checked = verify.image(webp)
        if not checked:
            self.logger.warning(f"{file_path.name} mantido: {webp.name} — {checked}")
            self.note(detail=str(checked))
            return "invalid_webp"
        try:
            self.discard(file_path, reason=f"convertido para {webp.name}")
            return "deleted"
        except (OSError, TrashError) as exc:
            self.logger.error(f"Erro ao descartar {file_path.name}: {exc}")
            return "error"
