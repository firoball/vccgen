"""Folder listing and switching between projects."""
import os
import string
import sys
from pathlib import Path


class FileError(Exception):
    pass


def browse(directory):
    """Content of a folder. An empty name lists the drives on Windows."""
    if not directory and sys.platform == "win32":
        drives = [f"{d}:\\" for d in string.ascii_uppercase if os.path.exists(f"{d}:\\")]
        return {"directory": "", "parent": None, "folders": drives, "files": [], "separator": os.sep}
    path = Path(directory or os.sep).expanduser().resolve()
    # a name which does not exist yet shows the closest existing folder
    while not path.is_dir() and path != path.parent:
        path = path.parent
    folders, files = [], []
    with os.scandir(path) as entries:
        for entry in entries:
            if entry.name.startswith("."):
                continue
            try:
                (folders if entry.is_dir() else files).append(entry.name)
            except OSError:
                continue
    if path != path.parent:
        parent = str(path.parent)
    else:
        parent = "" if sys.platform == "win32" else None
    return {"directory": str(path), "parent": parent, "separator": os.sep,
            "folders": sorted(folders, key=str.lower), "files": sorted(files, key=str.lower)}


def project_paths(grammar, xml):
    """Absolute paths of a grammar and its configuration, as entered by the user."""
    if not grammar.strip() or not xml.strip():
        raise FileError("name both files")
    grammar, xml = (Path(p.strip()).expanduser().resolve() for p in (grammar, xml))
    if xml.suffix.lower() != ".xml":
        raise FileError("the configuration file has to end with .xml")
    if grammar.suffix.lower() in (".xml", ".log"):
        raise FileError(f"the grammar cannot be a {grammar.suffix} file")
    for path in (grammar, xml):
        if path.is_dir():
            raise FileError(f"{path} is a folder")
        if not path.parent.is_dir():
            raise FileError(f"folder not found: {path.parent}")
    return grammar, xml
