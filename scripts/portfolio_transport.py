"""Connection policy for the two portfolio publishers only."""
import contextlib
import sys
import time

from yeop_deploy_ci import Remote


def transient_handshake(error, remote):
    from paramiko import SSHException

    # After the server banner, fail closed on all host key, auth, SFTP
    # and ownership checks. Never repeat a transaction.
    if remote.t is not None and remote.t.remote_version:
        return False
    if isinstance(error, SSHException):
        return str(error).startswith("Error reading SSH protocol banner")
    return isinstance(error, (TimeoutError, ConnectionError, EOFError))


@contextlib.contextmanager
def connect(report):
    delays = (5, 15, 30)
    with contextlib.ExitStack() as stack:
        for attempt in range(1, len(delays) + 2):
            remote = Remote()
            report["ssh_attempts"] = attempt
            try:
                session = stack.enter_context(remote)
            except Exception as exc:
                # __exit__ is not automatically called if __enter__ fails.
                remote.__exit__(*sys.exc_info())
                if attempt > len(delays) or not transient_handshake(exc, remote):
                    raise
                delay = delays[attempt - 1]
                print(f"SSH handshake interrupted. Retry {attempt}/{len(delays)} in {delay}s.")
                time.sleep(delay)
            else:
                break
        # The lock and all remote reads and writes are outside the retry loop.
        yield session
