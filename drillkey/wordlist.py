from pathlib import Path
from typing import List

from drillkey.brute_force import MAX_PASSWORD_LENGTH


class WordlistError(ValueError):
    pass


def load_wordlist(path: str | Path) -> List[str]:
    wordlist_path = Path(path).expanduser()
    if not wordlist_path.exists():
        raise WordlistError(f"Wordlist file not found: {wordlist_path}")
    if not wordlist_path.is_file():
        raise WordlistError(f"Wordlist path is not a file: {wordlist_path}")
    if wordlist_path.suffix.lower() != ".txt":
        raise WordlistError("The wordlist must be a .txt file.")

    candidates: list[str] = []
    seen: set[str] = set()
    try:
        with wordlist_path.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                candidate = line.rstrip("\r\n")
                if (
                    candidate
                    and len(candidate) <= MAX_PASSWORD_LENGTH
                    and candidate not in seen
                ):
                    seen.add(candidate)
                    candidates.append(candidate)
    except OSError as exc:
        raise WordlistError(f"Could not read wordlist: {exc}") from exc
    return candidates
