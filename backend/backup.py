import argparse
import sqlite3
from contextlib import closing
from pathlib import Path


def copy_database(source, destination):
    source = Path(source).resolve(strict=True)
    destination = Path(destination).resolve()
    if destination.exists():
        raise FileExistsError(f"El destino ya existe: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as original:
        if original.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise RuntimeError("La base de origen requiere revisión.")
        with closing(sqlite3.connect(destination)) as copy:
            original.backup(copy)
            if copy.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise RuntimeError("La integridad de la copia no pudo verificarse.")
    return destination


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Copia o restaura una base SQLite en un archivo nuevo.")
    parser.add_argument("origen")
    parser.add_argument("destino")
    args = parser.parse_args()
    print(copy_database(args.origen, args.destino))
