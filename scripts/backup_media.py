"""Read an STO media backup from stdin, checking the full tar and gzip streams."""
import gzip
import shutil
import sys
import tarfile
import tempfile
from pathlib import Path, PurePosixPath


class BackupTarInfo(tarfile.TarInfo):
    @classmethod
    def frombuf(cls, buf, encoding, errors):
        # tarfile normally treats a malformed header after a valid member as EOF.
        try:
            return super().frombuf(buf, encoding, errors)
        except tarfile.EOFHeaderError:
            raise
        except tarfile.HeaderError as exc:
            raise tarfile.ReadError("Incomplete or invalid media tar header") from exc


def unpack(stream, directory):
    with gzip.GzipFile(fileobj=stream, mode="rb") as decoded:
        with tarfile.open(fileobj=decoded, mode="r|", tarinfo=BackupTarInfo) as archive:
            for member in archive:
                path = PurePosixPath(member.name)
                if path.is_absolute() or ".." in path.parts or not (member.isdir() or member.isfile()):
                    raise ValueError(f"Unsupported media archive member: {member.name!r}")
                archive.extract(member, directory, set_attrs=False)

            # The tar iterator consumed the first zero block. Require the second
            # and drain the gzip stream so a missing or invalid trailer is caught.
            if archive.fileobj.read(tarfile.BLOCKSIZE) != bytes(tarfile.BLOCKSIZE):
                raise tarfile.ReadError("Incomplete media tar end marker")
            for padding in iter(lambda: archive.fileobj.read(1024 * 1024), b""):
                if padding.strip(b"\0"):
                    raise tarfile.ReadError("Unexpected data after media tar end marker")


def restore(stream, root):
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root, prefix=".restore-") as temporary:
        staged = Path(temporary)
        unpack(stream, staged)
        for child in root.iterdir():
            if child == staged:
                continue
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child)
            else:
                child.unlink()
        for child in staged.iterdir():
            child.replace(root / child.name)


if __name__ == "__main__":
    if sys.argv[1:] == ["verify"]:
        with tempfile.TemporaryDirectory() as temporary:
            unpack(sys.stdin.buffer, Path(temporary))
    elif sys.argv[1:] == ["restore"]:
        restore(sys.stdin.buffer, Path("/app/media"))
    else:
        raise SystemExit("Expected verify or restore")
