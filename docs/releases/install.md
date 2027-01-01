### Installation

**Binary for a Linux PC (recommended, Python is not necessary):**
```bash
# Download emupipeline-linux-x86_64.tar.gz and its .sha256 from this page
sha256sum -c emupipeline-linux-x86_64.tar.gz.sha256
tar -xzf emupipeline-linux-x86_64.tar.gz
mkdir -p ~/.local/bin && mv emupipeline ~/.local/bin/
emupipeline --version
```
It needs glibc 2.39 or newer (Ubuntu 24.04, Fedora 40, and newer).

**Wheel (Python 3.11 or newer), from this page:**
```bash
pip install "$(ls ./emupipeline-*-py3-none-any.whl)[full]"
```

To check all the downloaded files: `sha256sum -c --ignore-missing SHA256SUMS.txt`.

### Files on this page
| File | Description |
|---|---|
| `*.whl` | Python wheel (pip install) |
| `*.tar.gz` (sdist) | Source distribution |
| `emupipeline-linux-x86_64.tar.gz` | Binary for Linux |
| `SHA256SUMS.txt` | Checksums of all the files |
