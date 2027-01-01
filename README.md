# DRILLKEY

DRILLKEY is a Windows local password-auditing interface for the SCARLET executable.

It sends candidate passwords through SCARLET's real machine authentication mode, so success is reported only by SCARLET itself. DRILLKEY does not read the account database or reproduce SCARLET authentication internally.

## Features

- Audit a text wordlist
- Generate brute-force candidates from 1–12 characters
- Verify candidates in configurable batches
- Display an animated ASCII terminal interface
- Open an authenticated SCARLET session after a match
- Keep the matched password out of terminal output and persistent settings

## Requirements

- Windows 11
- Python 3.10 or newer
- A built SCARLET executable
- No third-party Python packages

Build SCARLET first:

```powershell
cd C:\Projects\Scarlet
make
```

## Install and Run

```powershell
cd C:\Projects\DrillKey
python -m pip install -r requirements.txt
python .\main.py
```

## Main Menu

### Wordlist Audit

Loads a UTF-8 `.txt` file, removes blank lines and duplicates, and skips passwords longer than 12 characters.

### Brute-Force Audit

Searches lowercase letters, uppercase letters, digits, and special characters across lengths 1–12.

### Settings

Configures:

- SCARLET executable path
- Verification timeout
- Batch size

## Configuration

DrillKey stores non-secret settings in `drillkey_settings.json`. Candidate passwords are not written to settings or logs.

## Tests

```powershell
python -m unittest -v test_scarlet.py
```

The suite covers wordlists, candidate generation, result parsing, settings helpers, and live SCARLET authentication.

## Security Notice

This project is a local educational demonstration. It must only be used against accounts and systems you own or are authorized to test. SCARLET's demo password format is intentionally weak and reversible.
