"""
Nome de cada campo da configuração como a tela de Configurações mostra.

A chave (`videos.crf`) é a que o terminal e o arquivo usam, e continua visível ao lado.
Campo novo no schema: acrescente o nome aqui
(tests/unit/test_config.py::TestDescriptions::test_every_field_has_a_readable_name).
"""

from __future__ import annotations

from typing import Any

from emupipeline.core.config_schema import ConfigSchema, default_threads

LABELS: dict[str, str] = {
    "global.base_dir": "Pasta base",
    "global.logging_level": "Detalhe do log",
    "global.threads": "Arquivos ao mesmo tempo",
    "global.structured_logging": "Log em JSON",
    "paths.dat_file": "DAT mestre",
    "paths.catver_ini": "Gêneros (catver.ini)",
    "paths.input_roms": "Seus ROMs",
    "paths.output_roms": "ROMs organizados",
    "paths.images": "Imagens (capas, telas, logos)",
    "paths.images_inbox": "Imagens a organizar",
    "paths.videos": "Vídeos",
    "paths.output_xml": "gamelist.xml",
    "paths.output_dats": "DATs gerados",
    "paths.output_reports": "Relatórios",
    "paths.output_logs": "Logs",
    "paths.catalog_db": "Banco do catálogo",
    "paths.dats_dir": "DATs baixados",
    "scan.recursive": "Ler subpastas",
    "scan.max_depth": "Níveis de subpasta",
    "roms.enable_igir": "Usar o IGIR",
    "roms.split_by_driver": "Um DAT por sistema",
    "roms.combined_filename": "Nome do DAT único",
    "roms.organize_subfolders": "Uma subpasta por sistema",
    "roms.merge_mode": "Como juntar clones",
    "roms.filter_regions": "Ordem das regiões",
    "roms.threads_io": "Cópias ao mesmo tempo",
    "roms.generate_bios_file": "DAT separado para BIOS",
    "roms.bios_filename": "Nome do DAT de BIOS",
    "roms.exclude_clones": "Um jogo por família",
    "roms.igir_timeout_min": "Tempo máximo (minutos)",
    "roms.blacklist": "Palavras que excluem o jogo",
    "images.organization_mode": "Divisão em pastas",
    "images.media_folder": "Sistema/tipo da imagem",
    "images.mode": "Link ou cópia",
    "images.overwrite": "Substituir o que já existe",
    "images.fuzzy_threshold": "Semelhança mínima do nome",
    "images.valid_extensions": "Tipos de imagem",
    "images.fuzzy_action": "Nome parecido: o que fazer",
    "webp.quality": "Qualidade",
    "webp.source_extensions": "Tipos convertidos",
    "upscale.model": "Modelo",
    "upscale.models_dir": "Pasta de modelos próprios",
    "upscale.scale": "Quantas vezes ampliar",
    "upscale.output_format": "Formato da imagem ampliada",
    "upscale.tile": "Tamanho do bloco",
    "upscale.gpu_id": "Placa de vídeo",
    "upscale.threads": "Threads do upscayl",
    "upscale.parallel": "Imagens ao mesmo tempo",
    "upscale.post_preset": "Preset depois de ampliar",
    "upscale.max_long_side": "Não ampliar acima de (pixels)",
    "upscale.route": "Escolher o método por imagem",
    "upscale.timeout_min": "Tempo máximo por imagem (minutos)",
    "videos.codec": "Formato do vídeo",
    "videos.crf": "Qualidade × tamanho (CRF)",
    "videos.preset": "Velocidade",
    "videos.smart_skip": "Pular os que já estão prontos",
    "videos.extensions": "Tipos de vídeo",
    "videos.timeout_min": "Tempo máximo por vídeo (minutos)",
    "imaging.limits.memory": "Memória",
    "imaging.limits.map": "Memória mapeada",
    "imaging.limits.disk": "Disco temporário",
    "imaging.limits.time": "Tempo por chamada (segundos)",
    "imaging.limits.width": "Largura máxima",
    "imaging.limits.height": "Altura máxima",
    "imaging.limits.area": "Área máxima",
    "imaging.triage.min_long_side": "Imagem pequena: abaixo de (pixels)",
    "imaging.triage.blank_stddev": "Imagem vazia: variação abaixo de",
    "imaging.triage.blur_detail": "Imagem borrada: detalhe fino abaixo de",
    "imaging.triage.pixel_art_max_colors": "Pixel art: máximo de cores",
    "imaging.triage.dhash_distance": "Duplicatas: distância máxima",
    "imaging.presets": "Seus presets",
    "imaging.apply.preset": "Preset a aplicar",
    "imaging.apply.folders": "Só nestas pastas",
    "imaging.normalize.profiles": "Preset de cada pasta",
    "compare.source_a": "Primeira pasta",
    "compare.source_b": "Segunda pasta",
    "ports.source_dir": "Pasta dos ports",
    "ports.output_dir": "Onde gravar os atalhos",
    "ports.windows_runner": "Programa para jogos Windows",
    "ports.enable_gamemode": "Usar o GameMode",
    "ports.enable_mangohud": "Usar o MangoHud",
    "ports.windows_extensions": "Tipos de executável Windows",
    "ports.windows_environment": "Variáveis de ambiente",
    "compress.delete_original": "Tirar o original depois de conferir",
    "compress.output_dir": "Pasta de saída",
    "compress.rvz_compression": "Método do RVZ",
    "compress.rvz_level": "Nível do RVZ",
    "compress.psp_format": "Formato para PSP",
    "compress.dvd_codec": "Compressão do CHD de DVD",
    "compress.verify_level": "Conferência",
    "compress.timeout_min": "Tempo máximo por jogo (minutos)",
    "catalog.full_hash_max_mb": "Hash completo até (MB)",
    "catalog.system_aliases": "Nomes das suas pastas",
    "catalog.ignore_dirs": "Pastas a pular",
    "catalog.ignore_extensions": "Extensões a pular",
    "catalog.ignore_files": "Arquivos a pular",
    "safety.breaker.enabled": "Parar quando tudo falha",
    "safety.breaker.max_consecutive_errors": "Erros seguidos que param",
    "safety.breaker.max_error_ratio": "Fração de erros que para",
    "safety.breaker.min_errors": "Mínimo de erros",
    "safety.breaker.steps": "Ajuste por step",
    "tools": "Onde está cada programa",
}


def labelled_schema() -> dict[str, Any]:
    """O JSON Schema da configuração, com `label` em cada campo (a tela é gerada dele)."""
    schema: dict[str, Any] = ConfigSchema.model_json_schema(by_alias=True)

    def walk(spec: dict[str, Any], prefix: str) -> None:
        for key, prop in spec.get("properties", {}).items():
            dotted = prefix + key
            if "$ref" in prop:
                walk(schema["$defs"][prop["$ref"].rsplit("/", 1)[1]], f"{dotted}.")
            else:
                prop["label"] = LABELS.get(dotted, key)

    walk(schema, "")
    # Calculado na máquina (default_factory): o JSON Schema não traz.
    schema["$defs"]["GlobalConfig"]["properties"]["threads"]["default"] = default_threads()
    return schema
