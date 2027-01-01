import itertools
import string
from collections.abc import Iterator

LOWERCASE = string.ascii_lowercase
UPPERCASE = string.ascii_uppercase
DIGITS = string.digits
SPECIAL = r"!@#$%^&*()-_=+[]{};:,./?"

MAX_PASSWORD_LENGTH = 12


def calculate_search_space(alphabet: str, minimum: int, maximum: int) -> int:
    if not alphabet:
        raise ValueError("At least one character group must be selected.")
    if minimum < 1 or maximum < minimum:
        raise ValueError("Length range is invalid.")
    if maximum > MAX_PASSWORD_LENGTH:
        raise ValueError(f"Maximum length cannot exceed {MAX_PASSWORD_LENGTH}.")
    return sum(len(alphabet) ** length for length in range(minimum, maximum + 1))


def build_alphabet(lowercase=False, uppercase=False, numbers=False, special=False) -> str:
    parts = []
    if lowercase:
        parts.append(LOWERCASE)
    if uppercase:
        parts.append(UPPERCASE)
    if numbers:
        parts.append(DIGITS)
    if special:
        parts.append(SPECIAL)
    return "".join(dict.fromkeys("".join(parts)))


def generate_candidates(
    alphabet: str,
    minimum: int,
    maximum: int,
) -> Iterator[str]:
    space = calculate_search_space(alphabet, minimum, maximum)
    for length in range(minimum, maximum + 1):
        for chars in itertools.product(alphabet, repeat=length):
            yield "".join(chars)