"""Stage the Hugging Face Space files in a new output directory."""

from pathlib import Path
from shutil import copyfile
from sys import argv
from zipfile import ZIP_DEFLATED, ZipFile

repo = Path(__file__).resolve().parents[1]
target = Path(argv[1]).resolve()
target.mkdir(parents=True, exist_ok=False)
for file in (repo / "deploy" / "huggingface").iterdir():
    if file.is_file():
        copyfile(file, target / file.name)
with ZipFile(target / "sunosentry.zip", "w", compression=ZIP_DEFLATED) as archive:
    for files in ((repo / "src" / "sunosentry").glob("*.py"), (repo / "web").glob("product.*"), (repo / "web").glob("*-*.mjs")):
        for file in sorted(files):
            archive.write(file, file.relative_to(repo))
