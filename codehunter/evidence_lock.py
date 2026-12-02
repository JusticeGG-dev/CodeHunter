"""Acquire one nonblocking writer lock for an evidence directory."""
import errno
import os


def lock_evidence(directory):
    if os.name == "nt":
        # Keep the byte-range lock outside the frame directory and at a stable path.
        directory = directory.resolve()
        lock_path = directory.with_name(f".{directory.name}.lock")
        descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_BINARY, 0o600)
        lock = lock_windows_file
    else:
        # Older processes lock the directory inode on POSIX.
        descriptor = os.open(directory, os.O_RDONLY)
        lock = lock_posix_directory
    return acquire(descriptor, lock)


def lock_workspace(path):
    flags = os.O_CREAT | os.O_RDWR
    if os.name == "nt":
        return acquire(os.open(path, flags | os.O_BINARY, 0o600), lock_windows_file)
    return acquire(os.open(path, flags, 0o600), lock_posix_directory)


def acquire(descriptor, lock):
    try:
        lock(descriptor)
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


def lock_windows_file(descriptor):
    import msvcrt

    try:
        msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
    except OSError as error:
        if error.errno == errno.EACCES:
            raise BlockingIOError(error.errno, error.strerror) from error
        raise


def lock_posix_directory(descriptor):
    import fcntl

    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
