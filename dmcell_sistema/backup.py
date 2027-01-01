"""Backup do dmcell.db e da pasta uploads em um .zip com data/hora.

  python backup.py                     faz um backup agora
  python backup.py --configurar        pergunta a pasta de destino e o horário diário (Windows)
  python backup.py --destino "G:\\Meu Drive\\Backup" --agendar 20:30
  python backup.py --cancelar-agendamento
"""
import argparse
import configparser
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

import banco

ARQ_CONFIG = banco.RAIZ / "config.ini"
TAREFA = "DMCell Backup"
PADRAO_NOME = re.compile(r"dmcell_backup_\d{4}-\d{2}-\d{2}_\d{6}\.zip")


def ler_config():
    c = configparser.ConfigParser(interpolation=None)
    c.read(ARQ_CONFIG, encoding="utf-8")
    destino = c.get("backup", "destino", fallback="").strip()
    try:
        manter = max(1, c.getint("backup", "manter", fallback=30))
    except ValueError:
        manter = 30
    return Path(destino) if destino else banco.RAIZ / "backups", manter


def gravar_config(destino, manter):
    c = configparser.ConfigParser(interpolation=None)
    c["backup"] = {"destino": str(destino), "manter": str(manter)}
    with open(ARQ_CONFIG, "w", encoding="utf-8") as f:
        c.write(f)


def existentes(destino):
    try:
        return sorted(p for p in Path(destino).iterdir() if PADRAO_NOME.fullmatch(p.name))
    except OSError:
        return []


def ultimo():
    lista = existentes(ler_config()[0])
    return lista[-1].name if lista else ""


def executar():
    destino, manter = ler_config()
    if not banco.DB.exists():
        raise OSError("dmcell.db ainda não existe")
    destino.mkdir(parents=True, exist_ok=True)
    nome = f"dmcell_backup_{datetime.now():%Y-%m-%d_%H%M%S}.zip"
    with tempfile.TemporaryDirectory() as tmp:
        copia = Path(tmp) / "dmcell.db"
        # A API de backup do SQLite gera cópia íntegra mesmo com o sistema em uso.
        origem, alvo = sqlite3.connect(str(banco.DB), timeout=30), sqlite3.connect(str(copia))
        try:
            origem.backup(alvo)
            if alvo.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise sqlite3.DatabaseError("cópia não passou na verificação de integridade")
        finally:
            alvo.close()
            origem.close()
        pacote = Path(tmp) / nome
        with zipfile.ZipFile(pacote, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(copia, "dmcell.db")
            if banco.UPLOADS.exists():
                for p in sorted(banco.UPLOADS.rglob("*")):
                    if p.is_file():
                        z.write(p, "uploads/" + p.relative_to(banco.UPLOADS).as_posix())
        # Copia com nome provisório e só então renomeia: nunca fica um .zip pela metade.
        parcial = destino / (nome + ".parcial")
        shutil.copyfile(pacote, parcial)
        parcial.replace(destino / nome)
    for velho in existentes(destino)[:-manter]:
        try:
            velho.unlink()
        except OSError:
            pass
    return destino / nome


def powershell(script):
    return subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                          capture_output=True, text=True, errors="replace")


def agendar(hora):
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", hora):
        sys.exit("Horário inválido. Use HH:MM, por exemplo 20:30.")
    if sys.platform != "win32":
        sys.exit("O agendamento automático só funciona no Windows.")
    q = lambda s: "'" + str(s).replace("'", "''") + "'"
    exe = Path(sys.executable).with_name("pythonw.exe")
    # StartWhenAvailable: se o notebook estava desligado no horário, roda ao ligar.
    r = powershell(f"""$ErrorActionPreference='Stop'
$a = New-ScheduledTaskAction -Execute {q(exe)} -Argument {q('"' + str(Path(__file__).resolve()) + '"')} -WorkingDirectory {q(Path(__file__).resolve().parent)}
$t = New-ScheduledTaskTrigger -Daily -At {q(hora)}
$s = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName {q(TAREFA)} -Action $a -Trigger $t -Settings $s -Force | Out-Null""")
    if r.returncode:
        sys.exit("Falha ao agendar: " + r.stderr.strip())
    print(f"Backup diário agendado para {hora}.")


def configurar():
    atual, manter = ler_config()
    print(f"Pasta atual dos backups: {atual}")
    d = input('Nova pasta (ex.: G:\\Meu Drive\\Backup DMCell) ou Enter para manter: ').strip().strip('"')
    if d:
        gravar_config(d, manter)
    print("Testando...")
    print("Backup criado:", executar())
    h = input("Horário do backup diário (HH:MM) ou Enter para não agendar: ").strip()
    if h:
        agendar(h)


def main():
    for fluxo in (sys.stdout, sys.stderr):  # pythonw não tem console: os fluxos são None
        if hasattr(fluxo, "reconfigure"):
            fluxo.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description="Backup do sistema D&M Cell")
    ap.add_argument("--configurar", action="store_true")
    ap.add_argument("--destino", help="grava a pasta de destino no config.ini")
    ap.add_argument("--manter", type=int, help="quantos backups conservar (padrão 30)")
    ap.add_argument("--agendar", metavar="HH:MM")
    ap.add_argument("--cancelar-agendamento", action="store_true")
    a = ap.parse_args()
    if a.configurar:
        return configurar()
    if a.cancelar_agendamento:
        r = powershell(f"Unregister-ScheduledTask -TaskName '{TAREFA}' -Confirm:$false")
        return print("Agendamento removido." if not r.returncode else "Não havia agendamento.")
    if a.destino or a.manter:
        d, m = ler_config()
        gravar_config(a.destino or d, max(1, a.manter or m))
    if a.agendar:
        agendar(a.agendar)
    print("Backup criado:", executar())


if __name__ == "__main__":
    try:
        main()
    except (OSError, sqlite3.Error) as e:
        try:
            with open(banco.RAIZ / "backup_erros.log", "a", encoding="utf-8") as f:
                f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {e}\n")
        finally:
            if sys.stdout:
                print("FALHA NO BACKUP:", e)
            sys.exit(1)
