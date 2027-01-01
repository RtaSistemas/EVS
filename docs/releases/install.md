### Instalação

**Binário para Linux PC (recomendado, sem Python):**
```bash
# Baixe emupipeline-linux-x86_64.tar.gz e o .sha256 desta página
sha256sum -c emupipeline-linux-x86_64.tar.gz.sha256
tar -xzf emupipeline-linux-x86_64.tar.gz
mkdir -p ~/.local/bin && mv emupipeline ~/.local/bin/
emupipeline --version
```
Precisa de glibc 2.39 ou mais nova (Ubuntu 24.04, Fedora 40 e mais novos).

**Wheel (Python 3.11+), baixada desta página:**
```bash
pip install "$(ls ./emupipeline-*-py3-none-any.whl)[full]"
```

Para conferir todos os arquivos baixados: `sha256sum -c --ignore-missing SHA256SUMS.txt`.

### Assets incluídos
| Arquivo | Descrição |
|---|---|
| `*.whl` | Python wheel (pip install) |
| `*.tar.gz` (sdist) | Source distribution |
| `emupipeline-linux-x86_64.tar.gz` | Binário standalone Linux |
| `SHA256SUMS.txt` | Checksums de todos os arquivos |
