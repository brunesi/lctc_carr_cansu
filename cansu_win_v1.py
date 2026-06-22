#!/usr/bin/env python3
"""
CANivete SUico para operacoes de engenharia nos carregadores.

Versao Windows baseada no cansu_v18.py.

Usa Textual para selecionar uma acao e depois um ou mais carregadores.
Permite marcar multiplos carregadores na segunda tela antes de executar.
Gera um arquivo de log por sessao.

Arquivo externo esperado:
    carregadores.dsv

Formato:
    custom_id;ip
"""

from __future__ import annotations

import codecs
import csv
import os
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path, PurePosixPath
from typing import Callable

from rich.text import Text
from textual.app import App, ComposeResult
from textual.containers import Vertical
from textual.widgets import DataTable, Footer, Header, Input, Static


SSH_USER = "admin"
SSH_PORT = 5022
SSH_IDENTITY_FILE = Path.home() / ".ssh" / "id_ed25519_cp"
SSH_COMMAND = "ssh.exe"
SCP_COMMAND = "scp.exe"
REMOTE_PROJECT_DIR = '"$HOME/Projects/chargepoint"'

CHARGERS_FILE = Path.cwd() / "carregadores.dsv"
LOG_FILE_TIMESTAMP_FORMAT = "%Y-%m-%d-%H-%M-%S"


@dataclass(frozen=True)
class Charger:
    custom_id: str
    ip: str


@dataclass(frozen=True)
class Action:
    key: str
    label: str
    command_builder: Callable[[Charger], str]


@dataclass(frozen=True)
class RunRequest:
    action: Action
    chargers: tuple[Charger, ...]
    log_pattern: str | None = None


@dataclass(frozen=True)
class RemoteRunResult:
    return_code: int
    export_path: str | None = None


def build_get_charges_today_command(charger: Charger) -> str:
    """Build the remote command for today's charge-log parser."""
    _ = charger
    today = date.today().isoformat()

    return (
        f"cd {REMOTE_PROJECT_DIR} && "
        f'python3.10 cargasdolog3.py "/media/pendrive/log/{today}/" --verbose=less'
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
        'if [ -d "$log_root" ]; then '
        'count=$(find "$log_root" -mindepth 1 -maxdepth 1 -type d | wc -l); '
        "oldest=$(find \"$log_root\" -mindepth 1 -maxdepth 1 -type d "
        "-printf '%f\\n' | sort | head -n 1); "
        "newest=$(find \"$log_root\" -mindepth 1 -maxdepth 1 -type d "
        "-printf '%f\\n' | sort | tail -n 1); "
        'printf \'Pastas de log: %s\\n\' "$count"; '
        'printf \'Pasta mais antiga: %s\\n\' "${oldest:-n/a}"; '
        'printf \'Pasta mais recente: %s\\n\' "${newest:-n/a}"; '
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


def sanitize_remote_filename_prefix(value: str) -> str:
    prefix = re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("._")
    return prefix or "carregador"


def validate_log_pattern(value: str) -> str:
    pattern = value.strip()
    if not pattern:
        raise ValueError("Informe uma data ou padrao de pasta.")

    if not re.fullmatch(r"[0-9.,*{}-]+", pattern):
        raise ValueError(
            "Use apenas numeros, hifen, ponto, virgula, asterisco e chaves."
        )

    return pattern


def build_extract_0464_not_11_e1_command(charger: Charger, log_pattern: str) -> str:
    """Build command to extract 04 64 lines except 04 64 11 and 04 64 e1."""
    safe_prefix = sanitize_remote_filename_prefix(charger.custom_id)

    script = (
        'cd "$HOME/Projects/chargepoint" && '
        "shopt -s nullglob; "
        f"files=(/media/pendrive/log/{log_pattern}/*.csv); "
        'if ((${#files[@]} == 0)); then '
        f"echo 'Nenhum .csv encontrado para /media/pendrive/log/{log_pattern}/*.csv'; "
        "exit 1; "
        "fi; "
        f'out="{safe_prefix}_$(date \'+%Y-%m-%d_%H-%M\').log"; '
        r"sed -n 's/.*\(04 64 [0-9a-fA-F][0-9a-fA-F].*\)/\1/p' "
        '"${files[@]}" '
        "| grep -viE '^04 64 (11|e1)' > \"$out\"; "
        "printf 'Arquivo gerado: %s/%s\\n' \"$PWD\" \"$out\"; "
        "printf '__CANSU_EXPORT_FILE__=%s/%s\\n' \"$PWD\" \"$out\"; "
        "printf 'Linhas: '; "
        "wc -l < \"$out\""
    )

    return f"bash -lc {shlex.quote(script)}"


def build_extract_0464_from_journal_24h_command(charger: Charger) -> str:
    """Build command to extract 04 64 lines from the last 24h of journal."""
    safe_prefix = sanitize_remote_filename_prefix(charger.custom_id)

    script = (
        'cd "$HOME/Projects/chargepoint" && '
        f'out="{safe_prefix}_$(date \'+%Y-%m-%d_%H-%M\').log"; '
        'journalctl -u chargepoint.service --since "24 hours ago" -o cat | '
        r"sed -E 's/\x1b\[[0-9;]*m//g; s/\[[0-9;]*m//g' | "
        r"sed -n 's/.*\(04 64 [0-9a-fA-F][0-9a-fA-F].*\)/\1/p' | "
        "grep -viE '^04 64 (11|e1)' > \"$out\"; "
        "printf 'Arquivo gerado: %s/%s\\n' \"$PWD\" \"$out\"; "
        "printf '__CANSU_EXPORT_FILE__=%s/%s\\n' \"$PWD\" \"$out\"; "
        "printf 'Linhas: '; "
        "wc -l < \"$out\""
    )

    return f"bash -lc {shlex.quote(script)}"


ACTIONS: tuple[Action, ...] = (
    Action("1", "Pegar cargas do log do dia", build_get_charges_today_command),
    Action(
        "2",
        "Listar bits de fonte dos modulos de potencia, hoje",
        build_list_power_module_bits_today_command,
    ),
    Action(
        "3",
        "Listar erros e warnings do journal de hoje",
        build_list_journal_errors_warnings_today_command,
    ),
    Action(
        "4",
        "Listar erros e warnings do journal de hoje, ignorar system lag",
        build_list_journal_errors_warnings_today_ignore_system_lag_command,
    ),
    Action("5", "Verificar pendrive e resumo dos logs", build_check_pendrive_logs_summary_command),
    Action(
        "6",
        "Mostrar erros de filesystem, pendrive, USB ou I/O no journal",
        build_list_filesystem_pendrive_usb_io_journal_today_command,
    ),
    Action(
        "7",
        "todas as linhas 04 64 de .csv /media que NAO sao 04 64 11 e 04 64 e1",
        build_get_charges_today_command,
    ),
    Action(
        "8",
        "todas as linhas 04 64 do journal em 24h que NAO sao 04 64 11 e 04 64 e1",
        build_extract_0464_from_journal_24h_command,
    ),
)


def read_chargers(path: Path = CHARGERS_FILE) -> list[Charger]:
    """Read custom_id;ip rows from carregadores.dsv."""
    chargers: list[Charger] = []

    with path.open("r", encoding="utf-8-sig", newline="") as dsv_file:
        reader = csv.reader(dsv_file, delimiter=";")
        for row in reader:
            if not row:
                continue

            first = row[0].strip()
            if not first or first.startswith("#"):
                continue

            if len(row) < 2:
                raise ValueError(f"Linha invalida em {path}: {row!r}")

            custom_id = first
            ip = row[1].strip()
            if not ip:
                raise ValueError(f"IP vazio em {path}: {row!r}")

            chargers.append(Charger(custom_id, ip))

    return chargers


def build_session_log_path() -> Path:
    timestamp = datetime.now().strftime(LOG_FILE_TIMESTAMP_FORMAT)
    return Path.cwd() / f"cansu_{timestamp}.log"


def emit_session_line(log_file, line: str = "") -> None:
    print(line)
    log_file.write(line + "\n")
    log_file.flush()


def emit_output_chunk(log_file, chunk: str) -> None:
    sys.stdout.write(chunk)
    sys.stdout.flush()
    log_file.write(chunk)
    log_file.flush()


def resolve_ssh_executable() -> str:
    configured = os.environ.get("CANSU_SSH")
    if configured:
        return configured

    return shutil.which(SSH_COMMAND) or shutil.which("ssh") or SSH_COMMAND


def resolve_scp_executable() -> str:
    configured = os.environ.get("CANSU_SCP")
    if configured:
        return configured

    return shutil.which(SCP_COMMAND) or shutil.which("scp") or SCP_COMMAND


def build_ssh_args(charger: Charger, remote_command: str) -> list[str]:
    return [
        resolve_ssh_executable(),
        "-tt",
        "-o",
        "BatchMode=yes",
        "-o",
        "PreferredAuthentications=publickey",
        "-o",
        "IdentityAgent=none",
        "-p",
        str(SSH_PORT),
        "-i",
        str(SSH_IDENTITY_FILE),
        "-o",
        "IdentitiesOnly=yes",
        f"{SSH_USER}@{charger.ip}",
        remote_command,
    ]


def build_scp_args(
    charger: Charger,
    remote_path: str,
    local_target: str,
    *,
    legacy_mode: bool = False,
) -> list[str]:
    args = [
        resolve_scp_executable(),
        "-o",
        "BatchMode=yes",
        "-o",
        "PreferredAuthentications=publickey",
        "-o",
        "IdentityAgent=none",
        "-P",
        str(SSH_PORT),
        "-i",
        str(SSH_IDENTITY_FILE),
        "-o",
        "IdentitiesOnly=yes",
    ]

    if legacy_mode:
        args.append("-O")

    args.extend(
        [
            f"{SSH_USER}@{charger.ip}:{remote_path}",
            local_target,
        ]
    )
    return args


def build_remote_command(charger: Charger, action: Action, log_pattern: str | None) -> str:
    if action.key == "7":
        if log_pattern is None:
            raise ValueError("A acao 7 exige uma data ou padrao de pasta.")
        return build_extract_0464_not_11_e1_command(charger, log_pattern)

    return action.command_builder(charger)


def stream_process_output(process: subprocess.Popen, log_file) -> str:
    assert process.stdout is not None
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    output_parts: list[str] = []

    while True:
        chunk = os.read(process.stdout.fileno(), 4096)
        if not chunk:
            break

        text = decoder.decode(chunk)
        output_parts.append(text)
        emit_output_chunk(log_file, text)

    tail = decoder.decode(b"", final=True)
    if tail:
        output_parts.append(tail)
        emit_output_chunk(log_file, tail)

    return "".join(output_parts)


def parse_export_path(output: str) -> str | None:
    match = re.search(r"^__CANSU_EXPORT_FILE__=(.+?)\s*$", output, re.MULTILINE)
    if match is None:
        return None

    return match.group(1).strip()


def run_remote_command(
    charger: Charger,
    action: Action,
    log_file,
    log_pattern: str | None = None,
) -> RemoteRunResult:
    remote_command = build_remote_command(charger, action, log_pattern)
    ssh_args = build_ssh_args(charger, remote_command)

    emit_session_line(log_file)
    emit_session_line(log_file, "=" * 80)
    emit_session_line(log_file, f"{charger.custom_id} ({charger.ip})")
    emit_session_line(log_file, f"Acao: {action.label}")
    if action.key == "7":
        emit_session_line(log_file, f"Padrao de log: {log_pattern}")
    emit_session_line(log_file, f"Comando remoto: {remote_command}")
    emit_session_line(log_file, "=" * 80)

    try:
        process = subprocess.Popen(
            ssh_args,
            stdin=None,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            bufsize=0,
        )
    except FileNotFoundError:
        emit_session_line(log_file, "ERRO: ssh.exe nao encontrado no PATH.")
        return RemoteRunResult(127)

    output = stream_process_output(process, log_file)
    return_code = process.wait()
    emit_session_line(log_file)
    emit_session_line(log_file, f"Codigo de retorno SSH: {return_code}")
    return RemoteRunResult(return_code, parse_export_path(output))


def run_scp_process(args: list[str], log_file) -> int:
    try:
        process = subprocess.Popen(
            args,
            stdin=None,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            bufsize=0,
        )
    except FileNotFoundError:
        emit_session_line(log_file, "ERRO: scp.exe nao encontrado no PATH.")
        return 127

    stream_process_output(process, log_file)
    return process.wait()


def download_remote_file(charger: Charger, remote_path: str, log_file) -> int:
    local_name = PurePosixPath(remote_path).name
    local_path = Path.cwd() / local_name

    emit_session_line(log_file)
    emit_session_line(log_file, f"Baixando arquivo remoto: {remote_path}")
    emit_session_line(log_file, f"Destino local: {local_path}")

    return_code = run_scp_process(
        build_scp_args(charger, remote_path, "."),
        log_file,
    )

    if return_code != 0:
        emit_session_line(
            log_file,
            "scp falhou no modo padrao; tentando novamente com protocolo SCP legado (-O).",
        )
        return_code = run_scp_process(
            build_scp_args(charger, remote_path, ".", legacy_mode=True),
            log_file,
        )

    emit_session_line(log_file, f"Codigo de retorno SCP: {return_code}")
    return return_code


class CansuApp(App[RunRequest | None]):
    """Textual app for choosing one action and one or more chargers."""

    CSS = """
    Screen {
        layout: vertical;
    }

    #body {
        height: 1fr;
    }

    #title {
        padding: 1 2;
        text-style: bold;
    }

    #hint {
        padding: 0 2 1 2;
        color: $text-muted;
    }

    DataTable {
        height: 1fr;
    }
    """

    BINDINGS = [
        ("q", "quit_without_run", "Sair"),
        ("escape", "go_back", "Voltar"),
        ("space", "toggle_charger", "Marcar"),
        ("a", "select_all", "Todos"),
        ("n", "select_none", "Nenhum"),
        ("enter", "confirm", "Confirmar"),
    ]

    def __init__(self, chargers: list[Charger]) -> None:
        super().__init__()
        self.chargers = chargers
        self.mode = "actions"
        self.selected_action: Action | None = None
        self.selected_charger_indexes: set[int] = set()
        self.log_pattern: str | None = None

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with Vertical(id="body"):
            yield Static(id="title")
            yield Static(id="hint")
            yield Input(id="log_pattern_input")
            yield DataTable(id="table")
        yield Footer()

    def on_mount(self) -> None:
        self.title = "CANSU Windows"
        self.show_actions()

    def show_actions(self) -> None:
        self.mode = "actions"
        table = self.query_one("#table", DataTable)
        input_widget = self.query_one("#log_pattern_input", Input)
        input_widget.display = False
        table.display = True
        table.clear(columns=True)
        table.cursor_type = "row"
        table.add_columns("Tecla", "Acao")
        for action in ACTIONS:
            table.add_row(action.key, action.label)

        self.query_one("#title", Static).update("Escolha a acao")
        self.query_one("#hint", Static).update(
            "Use as setas e Enter, ou pressione o numero da acao."
        )
        table.focus()

    def show_log_pattern(self) -> None:
        self.mode = "log_pattern"
        table = self.query_one("#table", DataTable)
        input_widget = self.query_one("#log_pattern_input", Input)
        table.display = False
        input_widget.display = True
        input_widget.value = date.today().isoformat()
        input_widget.placeholder = "2026-05-24"

        self.query_one("#title", Static).update("Informe a data ou padrao da pasta de log")
        self.query_one("#hint", Static).update(
            "Exemplos:\n"
            "  2026-05-24\n"
            "  2026-05-2{2..4}\n"
            "  2026-05-2*"
        )
        input_widget.focus()
        input_widget.cursor_position = len(input_widget.value)

    def show_chargers(self) -> None:
        self.mode = "chargers"
        table = self.query_one("#table", DataTable)
        input_widget = self.query_one("#log_pattern_input", Input)
        input_widget.display = False
        table.display = True
        table.clear(columns=True)
        table.cursor_type = "row"
        table.add_columns("Sel", "Carregador", "IP")

        for index, charger in enumerate(self.chargers):
            selected = "[x]" if index in self.selected_charger_indexes else "[ ]"
            table.add_row(Text(selected), charger.custom_id, charger.ip)

        action_label = self.selected_action.label if self.selected_action else ""
        self.query_one("#title", Static).update(f"Escolha os carregadores - {action_label}")
        self.query_one("#hint", Static).update(
            "Espaco marca/desmarca, A marca todos, N limpa, Enter executa."
        )
        table.focus()

    def choose_action_by_index(self, index: int) -> None:
        if 0 <= index < len(ACTIONS):
            self.selected_action = ACTIONS[index]
            self.selected_charger_indexes.clear()
            self.log_pattern = None
            if self.selected_action.key == "7":
                self.show_log_pattern()
            else:
                self.show_chargers()

    def choose_action_by_key(self, key: str) -> None:
        for index, action in enumerate(ACTIONS):
            if action.key == key:
                self.choose_action_by_index(index)
                return

    def current_row_index(self) -> int:
        table = self.query_one("#table", DataTable)
        return int(table.cursor_row)

    def on_key(self, event) -> None:
        key = str(event.key).lower()
        if self.mode == "actions":
            action_keys = {action.key for action in ACTIONS}
            if key in action_keys:
                event.prevent_default()
                self.choose_action_by_key(key)

    def on_data_table_row_selected(self, event) -> None:
        if getattr(event, "data_table", None) is not self.query_one("#table", DataTable):
            return

        event.stop()
        self.action_confirm()

    def on_input_submitted(self, event) -> None:
        if getattr(event, "input", None) is not self.query_one("#log_pattern_input", Input):
            return

        event.stop()
        self.confirm_log_pattern(event.value)

    def confirm_log_pattern(self, value: str | None = None) -> None:
        input_widget = self.query_one("#log_pattern_input", Input)
        raw_value = input_widget.value if value is None else value

        try:
            self.log_pattern = validate_log_pattern(raw_value)
        except ValueError as exc:
            self.query_one("#hint", Static).update(
                "Valor invalido: "
                f"{exc}\n\n"
                "Exemplos:\n"
                "  2026-05-24\n"
                "  2026-05-2{2..4}\n"
                "  2026-05-2*"
            )
            input_widget.focus()
            return

        self.show_chargers()

    def action_confirm(self) -> None:
        if self.mode == "actions":
            self.choose_action_by_index(self.current_row_index())
            return

        if self.mode == "log_pattern":
            self.confirm_log_pattern()
            return

        if self.mode == "chargers" and self.selected_action is not None:
            if not self.selected_charger_indexes:
                self.query_one("#hint", Static).update(
                    "Selecione pelo menos um carregador antes de executar."
                )
                return

            selected_chargers = tuple(
                self.chargers[index] for index in sorted(self.selected_charger_indexes)
            )
            self.exit(RunRequest(self.selected_action, selected_chargers, self.log_pattern))

    def action_toggle_charger(self) -> None:
        if self.mode != "chargers":
            return

        index = self.current_row_index()
        if not 0 <= index < len(self.chargers):
            return

        if index in self.selected_charger_indexes:
            self.selected_charger_indexes.remove(index)
        else:
            self.selected_charger_indexes.add(index)

        self.show_chargers()
        table = self.query_one("#table", DataTable)
        table.move_cursor(row=index)

    def action_select_all(self) -> None:
        if self.mode == "chargers":
            self.selected_charger_indexes = set(range(len(self.chargers)))
            self.show_chargers()

    def action_select_none(self) -> None:
        if self.mode == "chargers":
            self.selected_charger_indexes.clear()
            self.show_chargers()

    def action_go_back(self) -> None:
        if self.mode == "log_pattern":
            self.show_actions()
            return

        if self.mode == "chargers":
            if self.selected_action is not None and self.selected_action.key == "7":
                self.show_log_pattern()
            else:
                self.show_actions()

    def action_quit_without_run(self) -> None:
        self.exit(None)


def run_request(request: RunRequest) -> int:
    log_path = build_session_log_path()

    with log_path.open("w", encoding="utf-8", newline="") as log_file:
        emit_session_line(log_file, f"CANSU Windows - {datetime.now().isoformat(timespec='seconds')}")
        emit_session_line(log_file, f"Log da sessao: {log_path}")

        if not SSH_IDENTITY_FILE.exists():
            emit_session_line(
                log_file,
                f"AVISO: chave SSH nao encontrada: {SSH_IDENTITY_FILE}",
            )

        result = 0
        for charger in request.chargers:
            remote_result = run_remote_command(
                charger,
                request.action,
                log_file,
                request.log_pattern,
            )
            if remote_result.return_code != 0 and result == 0:
                result = remote_result.return_code

            if request.action.key in {"7", "8"} and remote_result.return_code == 0:
                if remote_result.export_path is None:
                    emit_session_line(
                        log_file,
                        "AVISO: caminho do arquivo exportado nao foi encontrado na saida SSH.",
                    )
                    if result == 0:
                        result = 1
                else:
                    scp_return_code = download_remote_file(
                        charger,
                        remote_result.export_path,
                        log_file,
                    )
                    if scp_return_code != 0 and result == 0:
                        result = scp_return_code

        emit_session_line(log_file)
        emit_session_line(log_file, f"Fim da sessao. Log salvo em: {log_path}")
        return result


def main() -> int:
    try:
        chargers = read_chargers()
    except FileNotFoundError:
        print(f"ERRO: arquivo nao encontrado: {CHARGERS_FILE}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        return 2

    if not chargers:
        print(f"ERRO: nenhum carregador encontrado em {CHARGERS_FILE}", file=sys.stderr)
        return 2

    app = CansuApp(chargers)
    request = app.run()
    if request is None:
        return 0

    return run_request(request)


if __name__ == "__main__":
    raise SystemExit(main())
