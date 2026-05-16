#!/usr/bin/env python3
"""
cansu.py - CANivete SUico para operacoes de engenharia nos carregadores.

Premissas desta versao inicial:
- Le carregadores.dsv no diretorio local.
- Arquivo separado por ponto-e-virgula: custom_id; ip
- Aceita linhas vazias e comentarios iniciados com #.
- Usa Textual para selecionar uma acao e depois um carregador.
- Destaca uma letra dentro da frase da acao; para a primeira acao, a tecla e 'g'.
- Fecha a interface antes de executar o SSH.
- Executa uma unica acao e termina.

Exemplo de carregadores.dsv:
    carrinho; 10.53.1.19
    poli; 10.53.1.21
    km3-1; 10.53.1.41
    himix14; 10.53.1.53
"""

from __future__ import annotations

import csv
import os
import shlex
import subprocess
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Callable

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Container, Vertical
from textual.widgets import Footer, Header, Label, ListItem, ListView


CHARGERS_FILE = Path("carregadores.dsv")
SSH_USER = "admin"
SSH_PORT = 5022
# Mesmo arquivo usado no themall8.py. Pode ser sobrescrito por variavel de ambiente:
#   export CANSU_IDENTITY_FILE="$HOME/.ssh/outra_chave"
DEFAULT_SSH_IDENTITY_FILE = Path.home() / ".ssh" / "id_ed25519_cp"
SSH_IDENTITY_FILE = Path(
    os.environ.get("CANSU_IDENTITY_FILE", str(DEFAULT_SSH_IDENTITY_FILE))
).expanduser()
REMOTE_PROJECT_DIR = "$HOME/Projects/chargepoint"


@dataclass(frozen=True)
class Charger:
    custom_id: str
    ip: str


@dataclass(frozen=True)
class Action:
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


def run_remote_command(charger: Charger, action: Action) -> int:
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
        print(
            f"CANsu: aviso: chave SSH nao encontrada: {SSH_IDENTITY_FILE}",
            file=sys.stderr,
        )

    ssh_command.extend([f"{SSH_USER}@{charger.ip}", remote_command])

    print()
    print(f"CANsu: executando '{action.label}' em {charger.custom_id} ({charger.ip})")
    print(f"CANsu: chave SSH: {SSH_IDENTITY_FILE}")
    print("-" * 72)
    print(" ".join(shlex.quote(part) for part in ssh_command))
    print("-" * 72)

    completed = subprocess.run(ssh_command)
    return completed.returncode


class CansuApp(App[tuple[Action, Charger] | None]):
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
    ]

    def __init__(self, chargers: list[Charger]) -> None:
        super().__init__()
        self.chargers = chargers
        self.selected_action: Action | None = None

    def compose(self) -> ComposeResult:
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
                yield ListView(
                    *[
                        ListItem(Label(f"{charger.custom_id:<24} {charger.ip}"))
                        for charger in self.chargers
                    ],
                    id="charger-list",
                )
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
            selected_charger = self.chargers[selected_index]
            self.exit((self.selected_action, selected_charger))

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

    selected_action, selected_charger = selection
    return run_remote_command(selected_charger, selected_action)


if __name__ == "__main__":
    raise SystemExit(main())
