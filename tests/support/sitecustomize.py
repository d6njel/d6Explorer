"""Nur für Testläufe (über PYTHONPATH): Abstürze lösen keine KDE-Absturzmeldung aus.

Der Prozess wird als "nicht dumpbar" markiert, dann ruft der Kernel keinen
Core-Dump-Dienst auf. Abstürze bleiben sichtbar: Exitcode, faulthandler-Stapel
und der Eintrag ANOM_ABEND im Systemprotokoll.
"""
import ctypes
import os

if os.environ.get("D6X_KEEP_COREDUMPS") != "1":
    ctypes.CDLL(None).prctl(4, 0, 0, 0, 0)  # PR_SET_DUMPABLE = 0
