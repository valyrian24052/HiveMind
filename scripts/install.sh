#!/bin/sh
# Installs HiveMind for this user on macOS or Linux:   sh install.sh
# To remove HiveMind again:                            sh install.sh --uninstall
# Every option:                                        sh install.sh --help
# This file only finds a Python 3; install.py, next to it, does the work.

here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd) || exit 1

for name in python3 python; do
    py=$(command -v "$name" 2>/dev/null) || continue
    case "$py" in
        */WindowsApps/*) continue ;;  # Git Bash on Windows: the Microsoft Store stub
    esac
    if "$py" -c 'import sys; sys.exit(sys.version_info < (3, 6))' </dev/null >/dev/null 2>&1; then
        exec "$py" "$here/install.py" "$@"
    fi
done

echo
echo "HiveMind needs Python 3.10 or later, and this computer has none."
if [ "$(uname -s 2>/dev/null)" = Darwin ]; then
    echo "  1. Install Python from https://www.python.org/downloads/ (or: brew install python)."
else
    echo "  1. Install Python 3.10 or later with your package manager,"
    echo "     for example: sudo apt install python3 python3-venv"
fi
echo "  2. Run this installer again."
exit 1
