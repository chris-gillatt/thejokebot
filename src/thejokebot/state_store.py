"""Generic domain-based state persistence helpers."""

import json
import os
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Any, Callable, Generator, TypeVar

T = TypeVar("T")
StateReadFailures = dict[str, tuple[str, Exception]]


class StateReadError(RuntimeError):
    """Raised when an update cannot safely read a selected state domain."""

    def __init__(self, failures: StateReadFailures) -> None:
        self.domains = tuple(sorted(failures))
        details = "; ".join(
            f"{domain} ({path}): {error}"
            for domain, (path, error) in sorted(failures.items())
        )
        super().__init__(f"Could not read selected state domain(s): {details}")


def _state_files(state_dir: Path, state_filenames: dict[str, str]) -> dict[str, str]:
    return {
        domain: str(state_dir / filename)
        for domain, filename in state_filenames.items()
    }


def _lock_files(
    state_dir: Path,
    state_filenames: dict[str, str],
    lock_dir_name: str,
) -> dict[str, str]:
    lock_directory = state_dir.parent / lock_dir_name
    return {
        domain: str(lock_directory / f"{filename}.lock")
        for domain, filename in state_filenames.items()
    }


def _normalise_domains(
    domains: str | tuple[str, ...],
    state_filenames: dict[str, str],
) -> tuple[str, ...]:
    selected = domains if isinstance(domains, tuple) else (domains,)
    unknown = set(selected) - set(state_filenames)
    if unknown:
        raise ValueError(f"Unknown state domain(s): {', '.join(sorted(unknown))}")
    return selected


@contextmanager
def _file_lock(path: str, mode: int, fcntl_module: Any) -> Generator[None, None, None]:
    with open(path, "w", encoding="utf-8") as handle:
        fcntl_module.flock(handle.fileno(), mode)
        try:
            yield
        finally:
            fcntl_module.flock(handle.fileno(), fcntl_module.LOCK_UN)


@contextmanager
def _state_locks(
    domains: tuple[str, ...],
    exclusive: bool,
    lock_files: dict[str, str],
    fcntl_module: Any,
) -> Generator[None, None, None]:
    if fcntl_module is None:
        yield
        return

    lock_mode = fcntl_module.LOCK_EX if exclusive else fcntl_module.LOCK_SH
    with ExitStack() as stack:
        for domain in sorted(domains):
            lock_path = lock_files[domain]
            Path(lock_path).parent.mkdir(parents=True, exist_ok=True)
            stack.enter_context(_file_lock(lock_path, lock_mode, fcntl_module))
        yield


def _load_state_unlocked(
    *,
    state_files: dict[str, str],
    normalise_state: Callable[[dict], dict],
    merge_domain_payload: Callable[[dict, str, dict], None],
) -> tuple[dict, StateReadFailures]:
    state = normalise_state({})
    failures: StateReadFailures = {}
    for domain, domain_file_path in state_files.items():
        try:
            with open(domain_file_path, encoding="utf-8") as state_handle:
                payload = json.load(state_handle)
            merge_domain_payload(state, domain, payload)
        except (OSError, ValueError) as exc:
            failures[domain] = (domain_file_path, exc)

    return normalise_state(state), failures


def _check_state_read(failures: StateReadFailures, required: tuple[str, ...]) -> None:
    selected_failures = {
        domain: failures[domain] for domain in required if domain in failures
    }
    if selected_failures:
        raise StateReadError(selected_failures)
    for domain, (path, error) in sorted(failures.items()):
        if not isinstance(error, FileNotFoundError):
            print(f"Warning: could not read {domain} state from {path}: {error}")


def _save_domain_unlocked(
    *,
    state: dict,
    domain: str,
    state_files: dict[str, str],
    normalise_state: Callable[[dict], dict],
    domain_payload: Callable[[dict, str], dict],
) -> None:
    state_file_path = state_files[domain]
    Path(state_file_path).parent.mkdir(parents=True, exist_ok=True)
    temporary_path = state_file_path + ".tmp"
    with open(temporary_path, "w", encoding="utf-8") as state_handle:
        json.dump(
            domain_payload(normalise_state(state), domain), state_handle, indent=2
        )
        state_handle.write("\n")
    os.replace(temporary_path, state_file_path)


def load_state(
    *,
    state_dir: Path,
    state_filenames: dict[str, str],
    lock_dir_name: str,
    fcntl_module: Any,
    required: str | tuple[str, ...],
    normalise_state: Callable[[dict], dict],
    merge_domain_payload: Callable[[dict, str, dict], None],
) -> dict:
    selected = _normalise_domains(required, state_filenames)
    with _state_locks(
        tuple(state_filenames),
        exclusive=False,
        lock_files=_lock_files(state_dir, state_filenames, lock_dir_name),
        fcntl_module=fcntl_module,
    ):
        state, failures = _load_state_unlocked(
            state_files=_state_files(state_dir, state_filenames),
            normalise_state=normalise_state,
            merge_domain_payload=merge_domain_payload,
        )
    _check_state_read(failures, selected)
    return state


def save_state(
    state: dict,
    *,
    domains: str | tuple[str, ...],
    state_dir: Path,
    state_filenames: dict[str, str],
    lock_dir_name: str,
    fcntl_module: Any,
    normalise_state: Callable[[dict], dict],
    domain_payload: Callable[[dict, str], dict],
    initialise: bool = False,
) -> None:
    selected = _normalise_domains(domains, state_filenames)
    with _state_locks(
        selected,
        exclusive=True,
        lock_files=_lock_files(state_dir, state_filenames, lock_dir_name),
        fcntl_module=fcntl_module,
    ):
        state_files = _state_files(state_dir, state_filenames)
        if initialise and any(Path(path).exists() for path in state_files.values()):
            raise FileExistsError(
                "Operational state already exists; initialise only a new instance"
            )
        for domain in selected:
            _save_domain_unlocked(
                state=state,
                domain=domain,
                state_files=state_files,
                normalise_state=normalise_state,
                domain_payload=domain_payload,
            )


def update_state(
    mutator: Callable[[dict], T],
    *,
    domains: str | tuple[str, ...],
    state_dir: Path,
    state_filenames: dict[str, str],
    lock_dir_name: str,
    fcntl_module: Any,
    normalise_state: Callable[[dict], dict],
    merge_domain_payload: Callable[[dict, str, dict], None],
    domain_payload: Callable[[dict, str], dict],
) -> T:
    selected = _normalise_domains(domains, state_filenames)
    with _state_locks(
        selected,
        exclusive=True,
        lock_files=_lock_files(state_dir, state_filenames, lock_dir_name),
        fcntl_module=fcntl_module,
    ):
        state_files = _state_files(state_dir, state_filenames)
        state, failures = _load_state_unlocked(
            state_files=state_files,
            normalise_state=normalise_state,
            merge_domain_payload=merge_domain_payload,
        )
        _check_state_read(failures, selected)

        result = mutator(state)
        for domain in selected:
            _save_domain_unlocked(
                state=state,
                domain=domain,
                state_files=state_files,
                normalise_state=normalise_state,
                domain_payload=domain_payload,
            )
        return result
