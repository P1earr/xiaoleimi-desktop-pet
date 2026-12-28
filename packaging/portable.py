from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

root = Path(".build/app")
files = {f.relative_to(root).as_posix(): f for f in root.rglob("*")
         if f.is_file() and "__pycache__" not in f.parts and f.suffix != ".pyc"}
dest = Path("release/XiaoLeimi-1.0.1-Portable.zip")
with ZipFile(dest, "w", ZIP_DEFLATED) as z:
    for name, file in files.items():
        z.write(file, name)
with ZipFile(dest) as z:
    for name, file in files.items():
        if z.read(name) != file.read_bytes():
            raise ValueError(name)
print(len(files), "files verified")
