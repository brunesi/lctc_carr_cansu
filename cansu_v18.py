#!/usr/bin/env python3
"""
cansu.py - CANivete SUico para operacoes de engenharia nos carregadores.

Premissas desta versao:
- Le carregadores.dsv no diretorio local.
- Arquivo separado por ponto-e-virgula: custom_id; ip
- Aceita linhas vazias e comentarios iniciados com #.
- Usa Textual para selecionar uma acao e depois um ou mais carregadores.
- Destaca uma letra dentro da frase da acao; para a primeira acao, a tecla e 'g'.
- Permite marcar multiplos carregadores na segunda tela antes de executar.
- Gera um arquivo de log por sessao, alem da saida em tela.
- Fecha a interface antes de executar o SSH.
- Executa uma unica acao em um ou mais carregadores e termina.

Exemplo de carregadores.dsv:
    carrinho; 10.53.1.19
    poli; 10.53.1.21
    km3-1; 10.53.1.41
    himix14; 10.53.1.53
"""

from __future__ import annotations

import csv
import os
import pty
import shlex
import subprocess
import sys
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Callable, TextIO

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Container, Vertical
from textual.widgets import Footer, Header, Label, ListItem, ListView


CHARGERS_FILE = Path("carregadores.dsv")
SSH_USER = "admin"
SSH_PORT = 5022
LOG_FILE_TIMESTAMP_FORMAT = "%Y-%m-%d-%H-%M-%S"
# Mesmo arquivo usado no themall8.py. Pode ser sobrescrito por variavel de ambiente:
#   export CANSU_IDENTITY_FILE="$HOME/.ssh/outra_chave"
DEFAULT_SSH_IDENTITY_FILE = Path.home() / ".ssh" / "id_ed25519_cp"
SSH_IDENTITY_FILE = Path(
    os.environ.get("CANSU_IDENTITY_FILE", str(DEFAULT_SSH_IDENTITY_FILE))
).expanduser()
REMOTE_PROJECT_DIR = "$HOME/Projects/chargepoint"


@dataclass(frozen=True)
class Charger:
    """Representa um carregador disponivel para selecao e acesso remoto."""

    custom_id: str
    ip: str


@dataclass(frozen=True)
class Action:
    """Descreve uma acao de menu, sua hotkey e o comando remoto associado."""

    key: str
    label: str
    highlight_char_index: int
    command_builder: Callable[[Charger], str]

    def rich_label(self) -> Text:
        """Return the action label with only the hotkey character highlighted."""
        text = Text()
        for index, char in enumerate(self.label):
            if index == self.highlight_char_index:
                text.append(char, style="bold yellow")
            else:
                text.append(char)
        return text


def build_get_charges_today_command(charger: Charger) -> str:
    """Build the remote shell command for today's charge-log extraction."""
    _ = charger  # Common action-builder signature; not needed by this action yet.
    today = date.today().isoformat()
    log_dir = f"/media/pendrive/log/{today}/"

    return (
        f'cd "{REMOTE_PROJECT_DIR}" && '
        f'python3.10 cargasdolog3.py "{log_dir}" --verbose=less'
    )


def build_list_power_module_bits_today_command(charger: Charger) -> str:
    """Build the remote command for today's non-clear module1/module2 bit lines."""
    _ = charger
    today = date.today().isoformat()
    log_dir = f"/media/pendrive/log/{today}"

    return (
        f'grep -a -E "module1|module2" "{log_dir}"/*.csv | '
        'grep -a -v "clear" | '
        "awk -F';' '!seen[$4]++'"
    )


def build_list_journal_errors_warnings_today_command(charger: Charger) -> str:
    """Build the remote command for today's journal errors and warnings."""
    _ = charger
    today = date.today().isoformat()
    since = f"{today} 00:00:00"
    until = f"{today} 23:59:59"

    pattern = (
        "error|erro|warning|warn|failed|failure|fail|"
        "exception|traceback|critical|fatal"
    )

    return (
        "journalctl -u chargepoint.service "
        f"--since {shlex.quote(since)} "
        f"--until {shlex.quote(until)} "
        "-o short-iso --no-pager | "
        f"grep -a -Ei {shlex.quote(pattern)} || "
        "echo 'Nenhum erro/warning encontrado no journal de hoje.'"
    )


def build_list_journal_errors_warnings_today_ignore_system_lag_command(
    charger: Charger,
) -> str:
    """Build today's journal errors/warnings command, excluding system lag lines."""
    _ = charger
    today = date.today().isoformat()
    since = f"{today} 00:00:00"
    until = f"{today} 23:59:59"

    pattern = (
        "error|erro|warning|warn|failed|failure|fail|"
        "exception|traceback|critical|fatal"
    )

    return (
        "journalctl -u chargepoint.service "
        f"--since {shlex.quote(since)} "
        f"--until {shlex.quote(until)} "
        "-o short-iso --no-pager | "
        f"grep -a -Ei {shlex.quote(pattern)} | "
        "grep -a -vi 'system lag' || "
        "echo 'Nenhum erro/warning encontrado no journal de hoje, ignorando system lag.'"
    )


def build_check_pendrive_logs_summary_command(charger: Charger) -> str:
    """Build the remote command for disk, pendrive and log-folder summary."""
    _ = charger

    return (
        "printf 'Uso de disco:\\n'; "
        "df -h / /media/pendrive 2>/dev/null || df -h; "
        "printf '\\nResumo /media/pendrive/log:\\n'; "
        "log_root='/media/pendrive/log'; "
        "if [ -d \"$log_root\" ]; then "
        "count=$(find \"$log_root\" -mindepth 1 -maxdepth 1 -type d | wc -l); "
        "oldest=$(find \"$log_root\" -mindepth 1 -maxdepth 1 -type d -printf '%f\\n' | sort | head -n 1); "
        "newest=$(find \"$log_root\" -mindepth 1 -maxdepth 1 -type d -printf '%f\\n' | sort | tail -n 1); "
        "printf 'Pastas de log: %s\\n' \"$count\"; "
        "printf 'Pasta mais antiga: %s\\n' \"${oldest:-n/a}\"; "
        "printf 'Pasta mais recente: %s\\n' \"${newest:-n/a}\"; "
        "else "
        "echo 'Pasta /media/pendrive/log nao encontrada.'; "
        "fi"
    )


def build_list_filesystem_pendrive_usb_io_journal_today_command(
    charger: Charger,
) -> str:
    """Build today's journal query for filesystem, pendrive, USB and I/O errors."""
    _ = charger
    today = date.today().isoformat()
    since = f"{today} 00:00:00"
    until = f"{today} 23:59:59"

    pattern = (
        "filesystem|file system|fsck|ext4|vfat|fat-fs|fuse|mount|umount|"
        "pendrive|media/pendrive|usb|usb-storage|uas|"
        "sd[a-z][0-9]*|blk_update_request|buffer i/o|i/o error|io error|"
        "input/output error|read-only file system|dirty bit|"
        "device descriptor|reset high-speed|disconnect"
    )

    return (
        "journalctl "
        f"--since {shlex.quote(since)} "
        f"--until {shlex.quote(until)} "
        "-o short-iso --no-pager | "
        f"grep -a -Ei {shlex.quote(pattern)} | "
        "grep -aEv '<info>|<debug>' || "
        "echo 'Nenhum erro de filesystem/pendrive/USB/I-O encontrado no journal de hoje.'"
    )


ACTIONS: list[Action] = [
    Action(
        key="g",
        label="Pegar cargas do log do dia",
        highlight_char_index=2,  # Pe[g]ar, sem colchetes na interface.
        command_builder=build_get_charges_today_command,
    ),
    Action(
        key="m",
        label="Listar bits de fonte dos módulos de potência, hoje",
        highlight_char_index=25,  # Listar bits de fonte dos [m]ódulos de potência, hoje
        command_builder=build_list_power_module_bits_today_command,
    ),
    Action(
        key="w",
        label="Listar erros e warnings do journal de hoje",
        highlight_char_index="Listar erros e warnings do journal de hoje".index("w"),
        command_builder=build_list_journal_errors_warnings_today_command,
    ),
    Action(
        key="s",
        label="Listar erros e warnings do journal de hoje, ignorar system lag",
        highlight_char_index=(
            "Listar erros e warnings do journal de hoje, ignorar system lag"
            .index("system")
        ),
        command_builder=build_list_journal_errors_warnings_today_ignore_system_lag_command,
    ),
    Action(
        key="p",
        label="Verificar pendrive e resumo dos logs",
        highlight_char_index="Verificar pendrive e resumo dos logs".index("p"),
        command_builder=build_check_pendrive_logs_summary_command,
    ),
    Action(
        key="f",
        label="Mostrar erros de filesystem, pendrive, USB ou I/O no journal",
        highlight_char_index=(
            "Mostrar erros de filesystem, pendrive, USB ou I/O no journal"
            .index("filesystem")
        ),
        command_builder=build_list_filesystem_pendrive_usb_io_journal_today_command,
    ),
]


def load_chargers(path: Path = CHARGERS_FILE) -> list[Charger]:
    """Load chargers from a semicolon-delimited local file."""
    if not path.exists():
        raise FileNotFoundError(f"Arquivo nao encontrado: {path}")

    chargers: list[Charger] = []

    with path.open("r", encoding="utf-8", newline="") as file:
        for line_number, raw_line in enumerate(file, start=1):
            stripped = raw_line.strip()

            if not stripped or stripped.startswith("#"):
                continue

            row = next(csv.reader([raw_line], delimiter=";"), [])
            if len(row) < 2:
                raise ValueError(
                    f"Linha {line_number} invalida em {path}: esperado 'custom_id; ip'."
                )

            custom_id = row[0].strip()
            ip = row[1].strip()

            if not custom_id or not ip:
                raise ValueError(
                    f"Linha {line_number} invalida em {path}: custom_id ou IP vazio."
                )

            chargers.append(Charger(custom_id=custom_id, ip=ip))

    if not chargers:
        raise ValueError(f"Nenhum carregador valido encontrado em {path}.")

    return chargers


def build_session_log_path(now: datetime | None = None) -> Path:
    """Return the log-file path for the current local session."""
    timestamp = (now or datetime.now()).strftime(LOG_FILE_TIMESTAMP_FORMAT)
    return Path.cwd() / f"cansu_{timestamp}.log"


def emit_session_line(
    log_file: TextIO | None,
    message: str = "",
    *,
    stream: TextIO = sys.stdout,
) -> None:
    """Write one line to the terminal and, when available, to the session log."""
    print(message, file=stream)
    stream.flush()

    if log_file is not None:
        print(message, file=log_file)
        log_file.flush()


def emit_output_chunk(log_file: TextIO | None, chunk: bytes) -> None:
    """Mirror raw process output to the terminal and the session log."""
    stdout_buffer = getattr(sys.stdout, "buffer", None)
    if stdout_buffer is not None:
        stdout_buffer.write(chunk)
        stdout_buffer.flush()
    else:
        sys.stdout.write(chunk.decode("utf-8", errors="replace"))
        sys.stdout.flush()

    if log_file is not None:
        log_file.write(chunk.decode("utf-8", errors="replace"))
        log_file.flush()


def run_ssh_command_with_live_output(
    ssh_command: list[str],
    log_file: TextIO | None,
) -> int:
    """Run SSH while mirroring the live output to screen and log."""
    if sys.stdin.isatty() and sys.stdout.isatty():

        def master_read(fd: int) -> bytes:
            chunk = os.read(fd, 4096)
            if chunk:
                if log_file is not None:
                    log_file.write(chunk.decode("utf-8", errors="replace"))
                    log_file.flush()
            return chunk

        wait_status = pty.spawn(ssh_command, master_read=master_read)
        return os.waitstatus_to_exitcode(wait_status)

    process = subprocess.Popen(
        ssh_command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )

    assert process.stdout is not None
    while True:
        chunk = process.stdout.read(4096)
        if not chunk:
            break
        emit_output_chunk(log_file, chunk)

    return process.wait()


def run_remote_command(
    charger: Charger,
    action: Action,
    log_file: TextIO | None,
) -> int:
    """Run the selected action on the selected remote charger."""
    remote_command = action.command_builder(charger)

    ssh_command = [
        "ssh",
        "-tt",  # Necessario para comandos remotos que usam terminal, como less.
        "-o",
        "BatchMode=yes",  # Nao pedir senha; falha se a chave SSH nao autenticar.
        "-o",
        "PreferredAuthentications=publickey",
        "-o",
        "IdentityAgent=none",  # Evita agent recusando assinatura da chave.
        "-p",
        str(SSH_PORT),
    ]

    if SSH_IDENTITY_FILE.exists():
        ssh_command.extend(["-i", str(SSH_IDENTITY_FILE), "-o", "IdentitiesOnly=yes"])
    else:
        emit_session_line(
            log_file,
            f"CANsu: aviso: chave SSH nao encontrada: {SSH_IDENTITY_FILE}",
            stream=sys.stderr,
        )

    ssh_command.extend([f"{SSH_USER}@{charger.ip}", remote_command])

    emit_session_line(log_file)
    emit_session_line(
        log_file,
        f"CANsu: executando '{action.label}' em {charger.custom_id} ({charger.ip})",
    )
    emit_session_line(log_file, f"CANsu: chave SSH: {SSH_IDENTITY_FILE}")
    emit_session_line(log_file, "-" * 72)
    emit_session_line(log_file, " ".join(shlex.quote(part) for part in ssh_command))
    emit_session_line(log_file, "-" * 72)

    return run_ssh_command_with_live_output(ssh_command, log_file)


def run_remote_commands(
    chargers: list[Charger],
    action: Action,
    log_file: TextIO | None,
) -> int:
    """Run the selected action for one or more chargers, in sequence."""
    exit_codes: list[int] = []

    for index, charger in enumerate(chargers, start=1):
        if len(chargers) > 1:
            emit_session_line(log_file)
            emit_session_line(log_file, f"CANsu: alvo {index}/{len(chargers)}")
        exit_codes.append(run_remote_command(charger, action, log_file))

    for exit_code in exit_codes:
        if exit_code != 0:
            return exit_code

    return 0


class CansuApp(App[tuple[Action, list[Charger]] | None]):
    """Single-view Textual app that collects action and charger selections."""

    TITLE = "cansu"

    CSS = """
    Screen {
        background: $surface;
    }

    #root {
        align: left top;
        width: 100%;
        height: 1fr;
        padding: 1 1;
    }

    #action-box {
        width: 100%;
        height: auto;
        padding: 0;
        margin: 0;
        layout: vertical;
    }

    #action-list {
        width: 100%;
        height: auto;
    }

    #charger-box {
        width: 100%;
        height: auto;
        padding: 0;
        margin: 0;
        layout: vertical;
    }

    .action-line {
        width: auto;
        height: 1;
        padding: 0;
        margin: 0;
    }

    .charger-line {
        width: auto;
        height: 1;
        padding: 0;
        margin: 0;
    }

    #charger-list {
        width: 100%;
        height: auto;
    }

    .hidden {
        display: none;
    }
    """

    BINDINGS = [
        Binding("ctrl+c", "cancel", "Sair", show=False),
        Binding("q", "cancel", "Sair"),
        Binding("escape", "cancel", "Sair", show=False),
        Binding("space", "toggle_charger_mark", "Marcar", show=True),
        Binding("a", "mark_all_chargers", "Marcar todas", show=True),
        Binding("c", "clear_charger_marks", "Limpar marcas", show=True),
    ]

    def __init__(self, chargers: list[Charger]) -> None:
        super().__init__()
        self.chargers = chargers
        self.selected_action: Action | None = None
        self.marked_charger_indices: set[int] = set()
        self.charger_labels: list[Label] = []

    def compose(self) -> ComposeResult:
        charger_items: list[ListItem] = []

        for charger in self.chargers:
            label = Label(
                self._format_charger_label(charger, marked=False),
                classes="charger-line",
            )
            self.charger_labels.append(label)
            charger_items.append(ListItem(label))

        yield Header(show_clock=True)
        with Container(id="root"):
            with Container(id="action-box"):
                yield ListView(
                    *[
                        ListItem(Label(action.rich_label(), classes="action-line"))
                        for action in ACTIONS
                    ],
                    id="action-list",
                )

            with Vertical(id="charger-box", classes="hidden"):
                yield ListView(*charger_items, id="charger-list")
        yield Footer()

    def on_mount(self) -> None:
        """Focus the action list so the current line is highlighted immediately."""
        self.query_one("#action-list", ListView).focus()

    def on_key(self, event) -> None:  # type: ignore[no-untyped-def]
        """Handle the action hotkey while the action panel is visible."""
        if self.selected_action is not None:
            return

        key = event.key.lower()
        for action in ACTIONS:
            if key == action.key:
                event.stop()
                self.selected_action = action
                self._show_charger_selection(action)
                return

    def _show_charger_selection(self, action: Action) -> None:
        """Hide the action panel and show the charger list."""
        action_box = self.query_one("#action-box")
        charger_box = self.query_one("#charger-box")
        charger_list = self.query_one("#charger-list", ListView)

        action_box.add_class("hidden")
        charger_box.remove_class("hidden")
        charger_list.focus()

    def _format_charger_label(self, charger: Charger, marked: bool) -> Text:
        """Render one charger line with a visible marked/unmarked prefix."""
        marker = "[x]" if marked else "[ ]"
        text = Text(f"{marker} {charger.custom_id:<24} {charger.ip}")
        text.stylize("bold green" if marked else "dim", 0, 3)
        return text

    def _refresh_charger_labels(self) -> None:
        """Update every charger line after a mark/unmark action."""
        for index, label in enumerate(self.charger_labels):
            label.update(
                self._format_charger_label(
                    self.chargers[index],
                    marked=index in self.marked_charger_indices,
                )
            )

    def _get_current_charger_index(self) -> int | None:
        """Return the highlighted charger index when the second panel is active."""
        if self.selected_action is None:
            return None

        return self.query_one("#charger-list", ListView).index

    def _get_chargers_to_run(self, fallback_index: int) -> list[Charger]:
        """Return marked chargers, or just the highlighted one when none are marked."""
        indices = (
            sorted(self.marked_charger_indices)
            if self.marked_charger_indices
            else [fallback_index]
        )
        return [self.chargers[index] for index in indices]

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        """Handle action or charger selection via Enter."""
        selected_index = event.list_view.index
        if selected_index is None:
            return

        if event.list_view.id == "action-list":
            selected_action = ACTIONS[selected_index]
            self.selected_action = selected_action
            self._show_charger_selection(selected_action)
            return

        if event.list_view.id == "charger-list":
            if self.selected_action is None:
                return
            self.exit(
                (
                    self.selected_action,
                    self._get_chargers_to_run(selected_index),
                )
            )

    def action_toggle_charger_mark(self) -> None:
        """Toggle the mark state of the currently highlighted charger."""
        current_index = self._get_current_charger_index()
        if current_index is None:
            return

        if current_index in self.marked_charger_indices:
            self.marked_charger_indices.remove(current_index)
        else:
            self.marked_charger_indices.add(current_index)

        self._refresh_charger_labels()

    def action_mark_all_chargers(self) -> None:
        """Mark every charger in the list."""
        if self.selected_action is None:
            return

        self.marked_charger_indices = set(range(len(self.chargers)))
        self._refresh_charger_labels()

    def action_clear_charger_marks(self) -> None:
        """Clear all charger marks."""
        if self.selected_action is None:
            return

        self.marked_charger_indices.clear()
        self._refresh_charger_labels()

    def action_cancel(self) -> None:
        """Quit without running a command."""
        self.exit(None)


def main() -> int:
    try:
        chargers = load_chargers()
    except (OSError, ValueError) as exc:
        print(f"Erro ao carregar {CHARGERS_FILE}: {exc}", file=sys.stderr)
        return 1

    selection = CansuApp(chargers).run()
    if selection is None:
        return 0

    selected_action, selected_chargers = selection
    log_path = build_session_log_path()
    log_file: TextIO | None = None

    try:
        try:
            log_file = log_path.open("w", encoding="utf-8")
        except OSError as exc:
            print(
                f"CANsu: aviso: nao foi possivel criar o log {log_path}: {exc}",
                file=sys.stderr,
            )

        if log_file is not None:
            emit_session_line(log_file, f"CANsu: arquivo de log: {log_path}")
            emit_session_line(log_file, f"CANsu: acao selecionada: {selected_action.label}")
            emit_session_line(log_file, "CANsu: carregadores selecionados:")
            for charger in selected_chargers:
                emit_session_line(log_file, f"  - {charger.custom_id} ({charger.ip})")

        return run_remote_commands(selected_chargers, selected_action, log_file)
    finally:
        if log_file is not None:
            log_file.close()


if __name__ == "__main__":
    raise SystemExit(main())
