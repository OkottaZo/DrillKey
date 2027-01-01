import ctypes
import math
import os
import sys
import time
import threading

from drillkey.brute_force import (
    MAX_PASSWORD_LENGTH,
    build_alphabet,
    calculate_search_space,
    generate_candidates,
)
from drillkey.scarlet_client import ScarletClient, ScarletError, ScarletTimeout
from drillkey.settings import load_settings, reset_settings, save_settings
from drillkey.wordlist import WordlistError, load_wordlist


RESET = "\033[0m"
RED = "\033[31m"
BRIGHT_RED = "\033[91m"
LIGHT_RED = "\033[38;5;203m"
DARK_RED = "\033[38;5;88m"
WHITE = "\033[97m"
GREY = "\033[90m"

WIDTH = 76
HEIGHT = 21
MAX_RADIUS = 9.0
BASE_X = 3
TARGET_FPS = 30.0
FRAME_TIME = 1.0 / TARGET_FPS
PHASE_SPEED = 3.8
SPIN_RAMP_SECONDS = 0.45

_SPARK_CONFIGS = (
    (0.00, 0.54, 10.5, -5.0, 0.00),
    (0.15, 0.64, 13.0,  4.4, 0.00),
    (0.30, 0.48,  9.2, -2.2, 0.00),
    (0.45, 0.70, 14.0,  1.8, 0.00),
    (0.60, 0.52, 10.0,  5.6, 0.35),
    (0.75, 0.66, 12.2, -5.8, 0.35),
    (0.88, 0.58,  8.4,  1.0, 0.60),
)


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return low if value < low else (high if value > high else value)


def _smoothstep(edge0: float, edge1: float, x: float) -> float:
    if edge1 == edge0:
        return 0.0
    t = _clamp((x - edge0) / (edge1 - edge0))
    return t * t * (3.0 - 2.0 * t)


def _eased_phase(elapsed: float) -> float:
    """Smoothly spool up rotation over the first SPIN_RAMP_SECONDS, then spin steadily."""
    if elapsed <= 0.0:
        return 0.0
    if elapsed < SPIN_RAMP_SECONDS:
        u = elapsed / SPIN_RAMP_SECONDS
        return PHASE_SPEED * (0.25 * elapsed + 0.75 * SPIN_RAMP_SECONDS * (u * u * u) / 3.0)
    ramp_end_phase = PHASE_SPEED * (0.25 * SPIN_RAMP_SECONDS + 0.25 * SPIN_RAMP_SECONDS)
    return ramp_end_phase + PHASE_SPEED * (elapsed - SPIN_RAMP_SECONDS)


_NUMBER_SCALES = (
    (10 ** 30, "nonillion"),
    (10 ** 27, "octillion"),
    (10 ** 24, "septillion"),
    (10 ** 21, "sextillion"),
    (10 ** 18, "quintillion"),
    (10 ** 15, "quadrillion"),
    (10 ** 12, "trillion"),
    (10 ** 9, "billion"),
    (10 ** 6, "million"),
    (10 ** 3, "thousand"),
)


def _format_count(value: int) -> str:
    """Human-readable word-scale counts (e.g. 1.65 million, 166.0 sextillion)."""
    if value < 1000:
        return f"{value:,}"
    for scale, name in _NUMBER_SCALES:
        if value >= scale:
            scaled = value / scale
            digits = 2 if scaled < 10.0 else 1
            return f"{scaled:.{digits}f} {name}"
    return f"{value:,}"


def _format_percent(percent: float) -> str:
    if percent == 0.0:
        return "0.0%"
    if percent < 0.0001:
        return "<0.0001%"
    if percent < 1.0:
        return f"{percent:.2f}%"
    return f"{percent:.1f}%"


def _format_rate(rate: float) -> str:
    if rate >= 1_000_000:
        return f"{rate / 1_000_000:.1f}M/s"
    if rate >= 10_000:
        return f"{rate / 1_000:.1f}k/s"
    return f"{rate:,.0f}/s"


def enable_ansi() -> None:
    if os.name == "nt":
        try:
            kernel = ctypes.windll.kernel32
            handle = kernel.GetStdHandle(-11)
            mode = ctypes.c_uint()
            if kernel.GetConsoleMode(handle, ctypes.byref(mode)):
                kernel.SetConsoleMode(handle, mode.value | 0x0004)
        except Exception:
            pass


def clear_screen() -> None:
    sys.stdout.write("\033[2J\033[H")
    sys.stdout.flush()


def wrap_angle(angle: float) -> float:
    return (angle + math.pi) % (2 * math.pi) - math.pi


def colorize_row(cells):
    output = []
    previous_color = None
    for char, color in cells:
        if color != previous_color:
            output.append(color if color else RESET)
            previous_color = color
        output.append(char)
    output.append(RESET)
    return "".join(output)


def build_drill(phase: float, offset: float = 0.0, energy: float = 0.0):
    """ASCII Rhydon-style spiral horn drill in a red/white/grey terminal palette."""
    energy = _clamp(energy)
    center = HEIGHT // 2
    length = WIDTH - BASE_X - 2
    offset_int = int(round(offset))
    twist = 0.34
    half_pi = math.pi / 2.0
    grid = [[(" ", None)] * WIDTH for _ in range(HEIGHT)]

    for row in range(HEIGHT):
        y = center - row
        for column in range(WIDTH):
            x = column - BASE_X - offset_int
            if x < 0 or x > length:
                continue
            t = x / length
            radius = MAX_RADIUS * ((1.0 - t) ** 0.82)
            if abs(y) > radius + 0.25:
                continue

            if x == 0:
                grid[row][column] = ("|", LIGHT_RED)
                continue
            if x >= length - 0.6 and abs(y) <= 0.65:
                grid[row][column] = (("@" if energy > 0.65 else ">"), WHITE)
                continue
            if radius - abs(y) < 0.75:
                grid[row][column] = ("\\" if y > 0 else "/", LIGHT_RED)
                continue

            v = max(-0.999, min(0.999, y / max(radius, 0.001)))
            theta = math.asin(v)
            depth = math.sqrt(max(0.0, 1.0 - v * v))
            light = depth * 0.68 + max(0.0, v) * 0.24
            boost = 0.07 * energy

            turn = round((theta + x * twist - phase) / math.pi)
            flute_angle = phase + turn * math.pi - x * twist
            crest = 1.0 - abs(theta - flute_angle) / half_pi
            crest = _clamp(crest)
            slope = -radius * twist * math.cos(flute_angle)
            diag = "\\" if slope < 0 else "/"

            if crest > 0.84 - boost:
                char = "@" if (crest > 0.94 and light > 0.40) or energy > 0.80 else "#"
                color = WHITE if (crest > 0.92 and light > 0.48) or energy > 0.88 else LIGHT_RED
            elif crest > 0.48 - boost:
                char = diag
                color = BRIGHT_RED if light > 0.45 else RED
            elif crest > 0.22 - boost:
                char = "=" if light > 0.62 else ("-" if light > 0.36 else ":")
                color = RED if light > 0.45 else DARK_RED
            else:
                char = ":" if light > 0.45 else "."
                color = DARK_RED
            grid[row][column] = (char, color)

    if energy > 0.10:
        tip_x = WIDTH - BASE_X - 2 + offset_int
        for seed, speed, vx, vy_drift, min_energy in _SPARK_CONFIGS:
            if energy < min_energy:
                continue
            age = (phase * 0.22 * speed + seed) % 1.0
            fade = _smoothstep(0.0, 0.08, age) * (1.0 - _smoothstep(0.35, 1.0, age))
            if fade < 0.25:
                continue
            sx = int(round(tip_x + age * vx))
            sy = int(round(center + age * vy_drift + (age ** 2) * 1.2))
            if 0 <= sy < HEIGHT and 0 <= sx < WIDTH:
                spark = "*" if energy > 0.65 else "+"
                color = WHITE if energy > 0.75 else BRIGHT_RED
                grid[sy][sx] = (spark, color)

    return [colorize_row(row) for row in grid]


def _build_header(badge: str = ""):
    title = RED + "                    D R I L L K E Y" + RESET
    if badge:
        title += "  " + (WHITE if badge == "BREACH" else BRIGHT_RED) + badge + RESET
    rule = GREY + "              " + "=" * 34 + RESET
    return ["", title, rule, ""]


def _ascii_progress_bar(percent: float, elapsed: float, width: int = 30, energy: float = 0.0) -> str:
    if percent < 0.05:
        pos = int((0.5 + 0.5 * math.sin(elapsed * 2.1 - math.pi * 0.5)) * (width - 1))
        head = BRIGHT_RED + ">" + RESET
        return (
            GREY + "[" + RESET
            + " " * max(0, pos) + head + " " * max(0, width - 1 - pos)
            + GREY + "]" + RESET
        )
    filled = min(width, int((percent / 100.0) * width))
    pulse = energy > 0.75
    body = (WHITE if pulse else BRIGHT_RED) + "#" * filled + RESET
    head = WHITE + "@" + RESET if pulse and filled < width else ""
    empty = "-" * max(0, width - filled - len(head))
    return GREY + "[" + RESET + body + head + GREY + empty + "]" + RESET


def _write_frame(lines):
    sys.stdout.write("\033[H" + "\n".join(line + "\033[K" for line in lines))
    sys.stdout.flush()


def animate_drill(duration: float = 4.0) -> None:
    clear_screen()
    sys.stdout.write("\033[?25l")
    try:
        phase = 0.0
        started = time.perf_counter()
        while time.perf_counter() - started < duration:
            frame_start = time.perf_counter()
            elapsed = frame_start - started
            phase = _eased_phase(elapsed)
            offset = round(0.5 + 0.5 * math.sin(elapsed * 5.0))
            energy = _smoothstep(0.0, SPIN_RAMP_SECONDS, elapsed) * 0.45
            output = _build_header()
            output.extend("  " + line for line in build_drill(phase, offset, energy))
            output.append("")
            _write_frame(output)
            remaining = FRAME_TIME - (time.perf_counter() - frame_start)
            if remaining > 0.001:
                time.sleep(remaining)
    except KeyboardInterrupt:
        pass
    finally:
        sys.stdout.write(RESET + "\033[?25h" + "\n")
        sys.stdout.flush()


def display_menu() -> None:
    print()
    print(RED + "========================================" + RESET)
    print(BRIGHT_RED + "                 DRILLKEY" + RESET)
    print(RED + "========================================" + RESET)
    print()
    print(WHITE + "[1]" + RESET + " Wordlist audit")
    print(WHITE + "[2]" + RESET + " Brute-force generator")
    print(WHITE + "[3]" + RESET + " Settings")
    print(WHITE + "[4]" + RESET + " Exit")


def prompt(text: str) -> str:
    return input(RED + text + RESET).strip()


def pause() -> None:
    input(GREY + "\nPress ENTER to return..." + RESET)


def resolve_executable(settings: dict, entered_path: str) -> str:
    entered_path = entered_path.strip()
    if entered_path:
        return entered_path
    return str(settings.get("scarlet_executable", "")).strip()


DEFAULT_AUDIT_BATCH_SIZE = 5000


def render_drill_progress(
    attempt: int,
    total: int,
    elapsed: float,
    frame: int | None = None,
    phase: float | None = None,
    rate: float | None = None,
    energy: float = 0.0,
    offset: float = 0.0,
    badge: str = "",
) -> None:
    if phase is None:
        phase = _eased_phase(elapsed) if frame is None else (frame * (PHASE_SPEED / TARGET_FPS))
    if rate is None:
        rate = (attempt / elapsed) if elapsed > 0.05 else 0.0
    percent = 100.0 if total <= 0 else min(100.0, (attempt * 100.0) / total)
    energy = _clamp(energy)

    bar = _ascii_progress_bar(percent, elapsed, 30, energy)
    telemetry = (
        WHITE + _format_percent(percent).rjust(9) + RESET
        + GREY + " | " + RESET
        + LIGHT_RED + f"{_format_count(attempt)} / {_format_count(total)}" + RESET
        + GREY + " | " + RESET
        + RED + _format_rate(rate) + RESET
        + GREY + " | " + RESET
        + GREY + f"{elapsed:.1f}s" + RESET
    )

    output = _build_header(badge or "DRILLING")
    shudder = 1 if (energy > 0.85 and math.sin(phase * 19.0) > 0.55) else 0
    lines = build_drill(phase, offset, energy)
    for index, line in enumerate(lines):
        pad = " " * (shudder if index % 2 == 0 else (1 - shudder))
        output.append("  " + pad + line)
    output.append("")
    output.append("  " + bar + "  " + telemetry)
    output.append("")
    _write_frame(output)


def render_breach(
    elapsed: float,
    attempt: int,
    total: int,
    password: str,
) -> None:
    """Brief ASCII breach payoff before opening SCARLET."""
    started = time.perf_counter()
    sys.stdout.write("\033[?25l")
    try:
        while True:
            frame_start = time.perf_counter()
            local = frame_start - started
            if local >= 1.15:
                break
            phase = _eased_phase(elapsed) + local * PHASE_SPEED * 0.55
            burst = 1.0 - _smoothstep(0.0, 1.15, local)
            energy = 0.75 + 0.25 * burst + 0.10 * math.sin(local * 26.0)
            percent = 100.0 if total <= 0 else min(100.0, (attempt * 100.0) / total)
            banner = BRIGHT_RED + "  **** L O C K   B R E A C H E D ****" + RESET
            mask_char = "#"
            credential = (
                "  " + GREY + "Credential: " + RESET
                + WHITE + mask_char * min(max(len(password), 1), 12) + RESET
            )
            stats = (
                "  " + GREY
                + f"{_format_count(attempt)} candidates - {elapsed:.1f}s"
                + RESET
            )
            bar = _ascii_progress_bar(percent, elapsed, 30, energy)
            output = _build_header("BREACH")
            output.extend("  " + line for line in build_drill(phase, burst * 2.0, energy))
            output.append("")
            output.append(banner)
            output.append(credential)
            output.append(stats)
            output.append("  " + bar)
            output.append("")
            _write_frame(output)
            remaining = FRAME_TIME - (time.perf_counter() - frame_start)
            if remaining > 0.001:
                time.sleep(remaining)
    finally:
        sys.stdout.write(RESET + "\033[?25h" + "\n")
        sys.stdout.flush()


def audit_candidates(
    client: ScarletClient,
    username: str,
    candidates,
    total: int,
    batch_size: int,
):
    """Run candidates through SCARLET in batches while the ASCII drill spins."""
    started = time.perf_counter()
    state_lock = threading.Lock()
    state = {"attempt": 0, "impact": 0.0}
    batch = []
    stop_animation = threading.Event()
    phase = 0.0
    last_frame = started

    def snapshot() -> tuple[int, float]:
        with state_lock:
            return state["attempt"], state["impact"]

    def set_attempt(value: int, impact: float = 0.0) -> None:
        with state_lock:
            state["attempt"] = value
            if impact > 0.0:
                state["impact"] = impact

    def spin_drill():
        nonlocal phase, last_frame
        clear_screen()
        sys.stdout.write("\033[?25l")
        sys.stdout.flush()
        try:
            while not stop_animation.is_set():
                frame_start = time.perf_counter()
                dt = _clamp(frame_start - last_frame, 0.0, 0.1)
                last_frame = frame_start
                elapsed = frame_start - started
                attempt, impact = snapshot()
                rate = (attempt / elapsed) if elapsed > 0.05 else 0.0
                intensity = _clamp(math.log1p(rate) / 11.0)

                with state_lock:
                    state["impact"] *= math.exp(-dt * 9.0)
                    if state["impact"] < 0.005:
                        state["impact"] = 0.0

                ramp = 0.25 + 0.75 * _smoothstep(0.0, SPIN_RAMP_SECONDS, elapsed)
                phase += PHASE_SPEED * ramp * (1.0 + 0.65 * intensity) * dt
                energy = _clamp(0.10 + 0.32 * intensity + 0.85 * impact)
                offset = impact * 1.6
                render_drill_progress(
                    attempt, total, elapsed, phase=phase, rate=rate,
                    energy=energy, offset=offset,
                )
                remaining = FRAME_TIME - (time.perf_counter() - frame_start)
                if remaining > 0.001:
                    stop_animation.wait(remaining)
            attempt, _ = snapshot()
            elapsed = time.perf_counter() - started
            render_drill_progress(attempt, total, elapsed, phase=phase)
        finally:
            sys.stdout.write(RESET + "\033[?25h" + "\n")
            sys.stdout.flush()

    def check_batch():
        results = client.authenticate_batch(username, batch)
        current, _ = snapshot()
        for index, result in enumerate(results):
            current += 1
            if result.authenticated:
                set_attempt(current, 1.0)
                return "SUCCESS", batch[index]
            if result.status == "ERROR":
                set_attempt(current)
                return "ERROR", result.detail
        set_attempt(current, 1.0 if len(results) >= 100 else 0.65)
        batch.clear()
        return None, ""

    animation_thread = threading.Thread(target=spin_drill, daemon=True)
    animation_thread.start()
    outcome = "COMPLETE"
    detail = ""
    try:
        for candidate in candidates:
            if len(candidate) > MAX_PASSWORD_LENGTH:
                continue
            batch.append(candidate)
            if len(batch) >= batch_size:
                outcome, detail = check_batch()
                if outcome is not None:
                    break
        if outcome == "COMPLETE" and batch:
            outcome, detail = check_batch()
    except (ScarletError, ScarletTimeout) as exc:
        outcome, detail = "ERROR", str(exc)
    except KeyboardInterrupt:
        outcome, detail = "CANCELLED", ""
    finally:
        stop_animation.set()
        animation_thread.join(timeout=1.0)

    if outcome == "SUCCESS":
        render_breach(time.perf_counter() - started, snapshot()[0], total, detail)
    return outcome, snapshot()[0], detail


def report_audit(
    outcome: str,
    attempt: int,
    total: int,
    detail: str,
    started: float,
    client: ScarletClient | None = None,
    username: str = "",
) -> None:
    elapsed = time.perf_counter() - started
    if outcome == "SUCCESS":
        print("\n" + RED + "[ SUCCESS ] Authentication succeeded." + RESET)
        if client is not None:
            try:
                clear_screen()
                client.open_authenticated_session(username, detail)
            except (ScarletError, ScarletTimeout) as exc:
                print(RED + f"[ ERROR ] Could not open SCARLET: {exc}" + RESET)
                pause()
        return
    elif outcome == "CANCELLED":
        print("\n" + RED + "[ CANCELLED ] Audit stopped." + RESET)
    elif outcome == "ERROR":
        print("\n" + RED + f"[ ERROR ] {detail}" + RESET)
    else:
        print("\n" + RED + "[ COMPLETE ] Candidates exhausted." + RESET)
    print(WHITE + f"Attempt: {_format_count(attempt)} / {_format_count(total)}" + RESET)
    print(WHITE + f"Elapsed: {elapsed:.1f}s" + RESET)
    pause()


def wordlist_audit(settings: dict) -> None:
    configured_executable = str(settings.get("scarlet_executable", "")).strip()
    executable_prompt = (
        f"\nSCARLET executable path [{configured_executable}]: "
        if configured_executable
        else "\nSCARLET executable path: "
    )
    executable = prompt(executable_prompt)
    executable = resolve_executable(settings, executable)
    if not executable:
        print(RED + "[ ERROR ] SCARLET executable path is required." + RESET)
        pause()
        return
    username = prompt("Target username: ")
    if not username:
        print(RED + "[ ERROR ] Username is required." + RESET)
        pause()
        return
    wordlist = prompt("Wordlist path: ")
    if not wordlist:
        print(RED + "[ ERROR ] Wordlist path is required." + RESET)
        pause()
        return

    try:
        candidates = load_wordlist(wordlist)
    except WordlistError as exc:
        print(RED + f"[ ERROR ] {exc}" + RESET)
        pause()
        return
    if not candidates:
        print(RED + "[ ERROR ] The wordlist contains no candidates." + RESET)
        pause()
        return

    client = ScarletClient(executable, float(settings.get("timeout_seconds", 15.0)))
    try:
        client.validate()
    except ScarletError as exc:
        print(RED + f"[ ERROR ] {exc}" + RESET)
        pause()
        return

    settings["scarlet_executable"] = executable
    save_settings(settings)
    print(WHITE + f"\nCandidates: {len(candidates):,}" + RESET)
    print(GREY + "Press Ctrl+C to cancel." + RESET)
    started = time.perf_counter()

    outcome, attempt, detail = audit_candidates(
        client,
        username,
        candidates,
        len(candidates),
        int(settings.get("batch_size", DEFAULT_AUDIT_BATCH_SIZE)),
    )
    report_audit(
        outcome,
        attempt,
        len(candidates),
        detail,
        started,
        client,
        username,
    )


def ask_yes_no(prompt_text: str) -> bool:
    return prompt(prompt_text).lower() in ("y", "yes")


def ask_positive_integer(prompt_text: str, maximum: int | None = None) -> int:
    while True:
        try:
            value = int(prompt(prompt_text))
            if value < 1:
                raise ValueError
            if maximum is not None and value > maximum:
                raise ValueError
            return value
        except ValueError:
            print(GREY + "Enter a positive integer within the allowed range." + RESET)


def brute_force_audit(settings: dict) -> None:
    configured_executable = str(settings.get("scarlet_executable", "")).strip()
    executable_prompt = (
        f"\nSCARLET executable path [{configured_executable}]: "
        if configured_executable
        else "\nSCARLET executable path: "
    )
    executable = prompt(executable_prompt)
    executable = resolve_executable(settings, executable)
    username = prompt("Target username: ")
    if not executable or not username:
        print(RED + "[ ERROR ] Executable path and username are required." + RESET)
        pause()
        return

    alphabet = build_alphabet(
        lowercase=True,
        uppercase=True,
        numbers=True,
        special=True,
    )
    minimum = 1
    maximum = 12
    print(WHITE + "\nCharacter groups: lowercase, uppercase, numbers, special" + RESET)
    print(WHITE + "Length range: 1-12 characters" + RESET)
    try:
        space = calculate_search_space(alphabet, minimum, maximum)
    except ValueError as exc:
        print(RED + f"[ ERROR ] {exc}" + RESET)
        pause()
        return
    print(WHITE + f"\nSearch space: {_format_count(space)} combinations" + RESET)
    print(GREY + "Each added character position multiplies the search space." + RESET)
    if not ask_yes_no("Start drilling? (y/n): "):
        pause()
        return

    client = ScarletClient(executable, float(settings.get("timeout_seconds", 15.0)))
    try:
        client.validate()
    except ScarletError as exc:
        print(RED + f"[ ERROR ] {exc}" + RESET)
        pause()
        return

    settings["scarlet_executable"] = executable
    save_settings(settings)
    started = time.perf_counter()
    outcome, attempt, detail = audit_candidates(
        client,
        username,
        generate_candidates(alphabet, minimum, maximum),
        space,
        int(settings.get("batch_size", DEFAULT_AUDIT_BATCH_SIZE)),
    )
    report_audit(
        outcome,
        attempt,
        space,
        detail,
        started,
        client,
        username,
    )


def settings_menu(settings: dict) -> None:
    print(WHITE + "\nCurrent executable: " + str(settings.get("scarlet_executable", "") or "(not set)") + RESET)
    print(WHITE + f"Timeout: {float(settings.get('timeout_seconds', 15.0)):.1f}s" + RESET)
    print(WHITE + f"Batch size: {int(settings.get('batch_size', DEFAULT_AUDIT_BATCH_SIZE))}" + RESET)
    print(GREY + "\n[1] Set SCARLET executable" + RESET)
    print(GREY + "[2] Set verification timeout" + RESET)
    print(GREY + "[3] Set batch size" + RESET)
    print(GREY + "[4] Reset settings" + RESET)
    print(GREY + "[5] Back" + RESET)
    choice = prompt("DRILLKEY > ")
    if choice == "1":
        executable = prompt("SCARLET executable path: ")
        if executable:
            settings["scarlet_executable"] = executable
            save_settings(settings)
            print(WHITE + "Executable setting saved." + RESET)
    elif choice == "2":
        timeout = ask_positive_integer("Timeout in seconds: ", 300)
        settings["timeout_seconds"] = float(timeout)
        save_settings(settings)
        print(WHITE + "Timeout setting saved." + RESET)
    elif choice == "3":
        batch_size = ask_positive_integer("Batch size (100-10000): ", 10000)
        if batch_size < 100:
            print(RED + "[ ERROR ] Batch size must be at least 100." + RESET)
        else:
            settings["batch_size"] = batch_size
            if save_settings(settings):
                print(WHITE + "Batch size saved." + RESET)
            else:
                print(RED + "[ ERROR ] Could not save settings." + RESET)
    elif choice == "4":
        if ask_yes_no("Reset all DRILLKEY settings? (y/n): "):
            settings.clear()
            settings.update(reset_settings())
            print(WHITE + "Settings reset." + RESET)
    pause()


def run_menu() -> None:
    enable_ansi()
    settings = load_settings()
    while True:
        clear_screen()
        display_menu()
        try:
            choice = prompt("\nDRILLKEY > ")
        except KeyboardInterrupt:
            choice = "5"
        if choice == "1":
            clear_screen()
            print(RED + "WORDLIST AUDIT" + RESET)
            wordlist_audit(settings)
        elif choice == "2":
            clear_screen()
            print(RED + "BRUTE-FORCE GENERATOR" + RESET)
            brute_force_audit(settings)
        elif choice == "3":
            clear_screen()
            print(RED + "SETTINGS" + RESET)
            settings_menu(settings)
        elif choice == "4":
            clear_screen()
            print(RED + "DRILLKEY shutting down..." + RESET)
            break
        else:
            print(GREY + "Invalid selection." + RESET)
            time.sleep(1)
