"""Paralleler Verzeichnis-Scanner ohne Rekursion."""
from __future__ import annotations

import os
import queue
import threading
from dataclasses import dataclass

MAX_DEPTH = 64
BATCH = 1000


@dataclass(slots=True)
class Item:
    name: str
    is_dir: bool
    size: int
    mtime: float
    hidden: bool
    dev: int
    ino: int


@dataclass(slots=True)
class Listing:
    path: str
    mtime: float
    items: list


def item_from_entry(entry: os.DirEntry, hidden: bool) -> Item:
    info = entry.stat(follow_symlinks=False)
    is_dir = entry.is_dir(follow_symlinks=False)
    return Item(entry.name, is_dir, info.st_size, info.st_mtime, hidden or entry.name.startswith("."),
                info.st_dev, info.st_ino)


def crawl(roots: list[str], ignore, cancel: threading.Event, on_batch, workers: int | None = None) -> None:
    """Durchläuft ``roots`` und ruft ``on_batch([Listing])`` im aufrufenden Thread auf.

    Verknüpfungen wird nicht gefolgt und Dateisystemgrenzen werden nicht überschritten.
    """
    workers = workers or min(8, os.cpu_count() or 2)
    tasks: queue.Queue = queue.Queue()
    output: queue.Queue = queue.Queue(maxsize=64)
    lock = threading.Lock()
    pending = [0]
    stop = threading.Event()

    for root in roots:
        try:
            info = os.stat(root)
        except OSError:
            continue
        pending[0] += 1
        tasks.put((root, info.st_dev, 0, False))
    if not pending[0]:
        return
    workers = max(1, workers)

    def halted() -> bool:
        return cancel.is_set() or stop.is_set()

    def publish(value) -> None:
        while not halted():
            try:
                output.put(value, timeout=0.05)
                return
            except queue.Full:
                continue

    def scan(path: str, device: int, depth: int, hidden: bool) -> None:
        try:
            mtime = os.stat(path).st_mtime
            iterator = os.scandir(path)
        except OSError:
            return
        items: list[Item] = []
        with iterator:
            try:
                for entry in iterator:
                    if halted():
                        return
                    try:
                        item = item_from_entry(entry, hidden)
                    except OSError:
                        continue
                    if item.is_dir:
                        if ignore.ignored_dir(entry.path, entry.name):
                            continue
                        if item.dev == device and depth < MAX_DEPTH:
                            with lock:
                                pending[0] += 1
                            tasks.put((entry.path, device, depth + 1, item.hidden))
                    elif ignore.ignored_file(entry.name):
                        continue
                    items.append(item)
                    if len(items) >= BATCH:
                        publish(Listing(path, mtime, items))
                        items = []
            except OSError:
                pass
        publish(Listing(path, mtime, items))

    def work() -> None:
        while not halted():
            try:
                task = tasks.get(timeout=0.05)
            except queue.Empty:
                with lock:
                    if pending[0] == 0:
                        return
                continue
            try:
                scan(*task)
            finally:
                with lock:
                    pending[0] -= 1

    threads = [threading.Thread(target=work, daemon=True, name="crawler") for _ in range(workers)]
    for thread in threads:
        thread.start()
    batch: list[Listing] = []
    count = 0
    try:
        while not cancel.is_set():
            try:
                listing = output.get(timeout=0.02)
            except queue.Empty:
                if batch:
                    on_batch(batch)
                    batch, count = [], 0
                if not any(t.is_alive() for t in threads) and output.empty():
                    break
                continue
            size = len(listing.items) + 1
            if batch and count + size > BATCH:
                on_batch(batch)
                batch, count = [], 0
            batch.append(listing)
            count += size
        if batch and not cancel.is_set():
            on_batch(batch)
    finally:
        stop.set()
        for thread in threads:
            thread.join(0.5)
