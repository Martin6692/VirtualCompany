"""Ledger: Konten (Geld) und Lager (Güter) aller Teilnehmer.

Grundregeln:
- Geld bewegt sich nur über Buchungen von Konto zu Konto. Es entsteht nirgends
  aus dem Nichts. Einzige Geldquellen sind System-Konten, die ins Minus gehen
  dürfen (Zentralbank, Staat). Daher gilt immer: Summe aller Salden = 0.
- Güter entstehen nur über Produktion (Rezepte) und verschwinden nur über
  Verbrauch. Jede Bewegung wird protokolliert.
- Beträge sind ganze Zahlen in Cent, damit keine Rundungsfehler entstehen.

Alles liegt in einer SQLite-Datei. Zusammengehörige Änderungen (z. B. Geld
gegen Ware bei einem Handel) passieren in einer Transaktion: ganz oder gar nicht.
"""

from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from virtualcompany.common.messages import now_iso

SYSTEM_BANK = "system:zentralbank"
SYSTEM_STATE = "system:staat"

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id             TEXT PRIMARY KEY,
    name           TEXT NOT NULL,
    kind           TEXT NOT NULL,
    allow_negative INTEGER NOT NULL DEFAULT 0,
    balance        INTEGER NOT NULL DEFAULT 0,
    created_tick   INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS transactions (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    tick   INTEGER NOT NULL,
    src    TEXT NOT NULL REFERENCES accounts(id),
    dst    TEXT NOT NULL REFERENCES accounts(id),
    amount INTEGER NOT NULL CHECK (amount > 0),
    kind   TEXT NOT NULL,
    memo   TEXT NOT NULL DEFAULT '',
    ts     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tx_src ON transactions(src);
CREATE INDEX IF NOT EXISTS idx_tx_dst ON transactions(dst);
CREATE TABLE IF NOT EXISTS holdings (
    account TEXT NOT NULL REFERENCES accounts(id),
    good    TEXT NOT NULL,
    qty     INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (account, good)
);
CREATE TABLE IF NOT EXISTS stock_moves (
    id    INTEGER PRIMARY KEY AUTOINCREMENT,
    tick  INTEGER NOT NULL,
    src   TEXT REFERENCES accounts(id),   -- NULL = produziert
    dst   TEXT REFERENCES accounts(id),   -- NULL = verbraucht
    good  TEXT NOT NULL,
    qty   INTEGER NOT NULL CHECK (qty > 0),
    kind  TEXT NOT NULL,
    memo  TEXT NOT NULL DEFAULT '',
    ts    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_moves_src ON stock_moves(src, good);
CREATE INDEX IF NOT EXISTS idx_moves_dst ON stock_moves(dst, good);
-- Unterbuchhaltung der Haushaltskonten der Städte: Haushaltskonto und Taschengeld je Person.
-- Die Summe aller Zeilen eines Elternkontos entspricht dessen Saldo (siehe sub_check).
CREATE TABLE IF NOT EXISTS sub_accounts (
    id        TEXT PRIMARY KEY,           -- <stadt>:h<N> (Haushalt) oder <stadt>:p<N> (Person)
    parent    TEXT NOT NULL REFERENCES accounts(id),
    kind      TEXT NOT NULL,              -- household | person
    name      TEXT NOT NULL,
    household TEXT NOT NULL,              -- Haushalts-ID (bei kind=household die eigene)
    balance   INTEGER NOT NULL DEFAULT 0,
    tick      INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_sub_parent ON sub_accounts(parent);
CREATE INDEX IF NOT EXISTS idx_sub_household ON sub_accounts(household);
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
-- Rechner der Welt (Anmeldung, Freigabe, Hardware). Überleben Neustarts und Savegame-Laden.
CREATE TABLE IF NOT EXISTS machines (
    id              TEXT PRIMARY KEY,
    mac             TEXT NOT NULL DEFAULT '',
    hostname        TEXT NOT NULL DEFAULT '',
    hardware        TEXT NOT NULL DEFAULT '{}',
    status          TEXT NOT NULL DEFAULT 'waiting',   -- waiting | approved
    node            TEXT,
    rejected        INTEGER NOT NULL DEFAULT 0,
    wipe_pending    INTEGER NOT NULL DEFAULT 0,
    first_seen      REAL NOT NULL DEFAULT 0,
    last_seen       REAL NOT NULL DEFAULT 0,
    checkpoint_tick INTEGER,
    checkpoint_ts   REAL
);
-- Letzter vollständiger Stand jedes Knotens (Stadt, Firma). Gehört zum Savegame.
CREATE TABLE IF NOT EXISTS node_states (
    node  TEXT PRIMARY KEY,
    tick  INTEGER NOT NULL,
    ts    REAL NOT NULL,
    state TEXT NOT NULL
);
"""


class LedgerError(Exception):
    """Allgemeiner Fehler im Ledger."""


class UnknownAccount(LedgerError):
    def __init__(self, account: str):
        super().__init__(f"unbekanntes Konto: {account}")
        self.account = account


class InsufficientFunds(LedgerError):
    def __init__(self, account: str, needed: int, available: int):
        super().__init__(f"Konto {account}: nicht genug Geld (braucht {needed}, hat {available})")
        self.account, self.needed, self.available = account, needed, available


class InsufficientGoods(LedgerError):
    def __init__(self, account: str, good: str, needed: int, available: int):
        super().__init__(f"Konto {account}: nicht genug {good} (braucht {needed}, hat {available})")
        self.account, self.good, self.needed, self.available = account, good, needed, available


def _positive_int(value: Any, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise LedgerError(f"{what} muss eine ganze Zahl > 0 sein, ist {value!r}")
    return value


class Ledger:
    def __init__(self, path: str | Path = ":memory:"):
        path = str(path)
        self.path = path
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        # isolation_level=None: Transaktionen steuern wir selbst (BEGIN/COMMIT)
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        if path != ":memory:":
            self._conn.execute("PRAGMA journal_mode = WAL")
            self._conn.execute("PRAGMA synchronous = NORMAL")
        self._lock = threading.RLock()
        self._depth = 0
        self._conn.executescript(SCHEMA)

    # --- Transaktionen ---------------------------------------------------------
    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            if self._depth:
                self._depth += 1
                try:
                    yield self._conn
                finally:
                    self._depth -= 1
                return
            self._conn.execute("BEGIN IMMEDIATE")
            self._depth = 1
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")
            finally:
                self._depth = 0

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # --- Allgemeiner Zugriff für Rechnerliste, Knotenstände u. Ä. ---------------
    def query(self, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, params)]

    def execute(self, sql: str, params: tuple = ()) -> int:
        """Eine Schreibanweisung in einer eigenen Transaktion. Gibt die Zahl geänderter Zeilen zurück."""
        with self._tx() as c:
            return c.execute(sql, params).rowcount

    # --- Sichern und Zurückspielen (Savegame, tägliche Sicherung) --------------
    def snapshot_to(self, target: str | Path) -> int:
        """Konsistente Kopie der ganzen Datenbank in eine neue Datei (SQLite-Backup). Gibt die Größe zurück."""
        target = Path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            target.unlink()
        with self._lock:
            dst = sqlite3.connect(str(target))
            try:
                self._conn.backup(dst)
                dst.execute("PRAGMA journal_mode = DELETE")   # eine einzige, in sich geschlossene Datei
            finally:
                dst.close()
        return target.stat().st_size

    def restore_from(self, source: str | Path, keep_tables: tuple[str, ...] = ("machines",)) -> None:
        """Den ganzen Inhalt durch den einer gesicherten Datei ersetzen. Die genannten Tabellen
        (Rechnerliste) behalten ihren aktuellen Inhalt."""
        source = str(source)
        with self._lock:
            kept = {t: self.query(f"SELECT * FROM {t}") for t in keep_tables}
            src = sqlite3.connect(source)
            try:
                src.backup(self._conn)
            finally:
                src.close()
            self._conn.execute("PRAGMA foreign_keys = ON")
            if self.path != ":memory:":
                self._conn.execute("PRAGMA journal_mode = WAL")
                self._conn.execute("PRAGMA synchronous = NORMAL")
            self._conn.executescript(SCHEMA)       # ältere Sicherungen kennen neuere Tabellen noch nicht
            with self._tx() as c:
                for table, rows in kept.items():
                    c.execute(f"DELETE FROM {table}")
                    for row in rows:
                        cols = ", ".join(row)
                        c.execute(f"INSERT INTO {table}({cols}) VALUES({', '.join('?' * len(row))})",
                                  tuple(row.values()))

    # --- Meta (kleine Schlüssel/Wert-Ablage) -----------------------------------
    def get_meta(self, key: str, default: str | None = None) -> str | None:
        with self._lock:
            row = self._conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def set_meta(self, key: str, value: str) -> None:
        with self._tx() as c:
            c.execute("INSERT INTO meta(key, value) VALUES(?, ?) "
                      "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))

    # --- Konten ----------------------------------------------------------------
    def ensure_account(self, account: str, name: str, kind: str,
                       allow_negative: bool = False, tick: int = 0) -> bool:
        """Konto anlegen, falls es fehlt. Gibt True zurück, wenn es neu ist."""
        with self._tx() as c:
            cur = c.execute(
                "INSERT OR IGNORE INTO accounts(id, name, kind, allow_negative, created_tick) "
                "VALUES(?, ?, ?, ?, ?)", (account, name, kind, int(allow_negative), tick))
            return cur.rowcount == 1

    def _require(self, c: sqlite3.Connection, account: str) -> sqlite3.Row:
        row = c.execute("SELECT * FROM accounts WHERE id = ?", (account,)).fetchone()
        if row is None:
            raise UnknownAccount(account)
        return row

    def account(self, account: str) -> dict[str, Any]:
        with self._lock:
            row = self._require(self._conn, account)
        return dict(row)

    def has_account(self, account: str) -> bool:
        with self._lock:
            return self._conn.execute("SELECT 1 FROM accounts WHERE id = ?", (account,)).fetchone() is not None

    def accounts(self, kind: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if kind:
                rows = self._conn.execute("SELECT * FROM accounts WHERE kind = ? ORDER BY id", (kind,))
            else:
                rows = self._conn.execute("SELECT * FROM accounts ORDER BY id")
            return [dict(r) for r in rows]

    def balance(self, account: str) -> int:
        return int(self.account(account)["balance"])

    # --- Geld ------------------------------------------------------------------
    def _move_money(self, c: sqlite3.Connection, src: str, dst: str, amount: int,
                    kind: str, memo: str, tick: int) -> int:
        if src == dst:
            raise LedgerError("Überweisung an sich selbst ist nicht erlaubt")
        s = self._require(c, src)
        self._require(c, dst)
        if not s["allow_negative"] and s["balance"] < amount:
            raise InsufficientFunds(src, amount, s["balance"])
        c.execute("UPDATE accounts SET balance = balance - ? WHERE id = ?", (amount, src))
        c.execute("UPDATE accounts SET balance = balance + ? WHERE id = ?", (amount, dst))
        cur = c.execute(
            "INSERT INTO transactions(tick, src, dst, amount, kind, memo, ts) VALUES(?, ?, ?, ?, ?, ?, ?)",
            (tick, src, dst, amount, kind, memo[:500], now_iso()))
        return int(cur.lastrowid)

    def transfer(self, src: str, dst: str, amount: int, kind: str = "transfer",
                 memo: str = "", tick: int = 0) -> int:
        amount = _positive_int(amount, "Betrag")
        with self._tx() as c:
            return self._move_money(c, src, dst, amount, kind, memo, tick)

    def transfer_via(self, src: str, via: str, dst: str, amount: int, kind_in: str = "transfer",
                     kind_out: str = "transfer", memo: str = "", tick: int = 0) -> int:
        """Geld über eine Zwischenstelle leiten (src -> via -> dst) in EINER Transaktion: entweder beide Buchungen
        oder keine. Der Saldo der Zwischenstelle bleibt unverändert, für src und dst ändert sich nichts gegenüber
        einer direkten Überweisung. Gibt die Nummer der zweiten Buchung zurück."""
        amount = _positive_int(amount, "Betrag")
        with self._tx() as c:
            self._move_money(c, src, via, amount, kind_in, memo, tick)
            return self._move_money(c, via, dst, amount, kind_out, memo, tick)

    # --- Güter -----------------------------------------------------------------
    def _change_goods(self, c: sqlite3.Connection, account: str, good: str, delta: int) -> None:
        self._require(c, account)
        row = c.execute("SELECT qty FROM holdings WHERE account = ? AND good = ?", (account, good)).fetchone()
        have = row["qty"] if row else 0
        if have + delta < 0:
            raise InsufficientGoods(account, good, -delta, have)
        c.execute("INSERT INTO holdings(account, good, qty) VALUES(?, ?, ?) "
                  "ON CONFLICT(account, good) DO UPDATE SET qty = qty + excluded.qty",
                  (account, good, delta))

    def _record_move(self, c: sqlite3.Connection, src: str | None, dst: str | None, good: str,
                     qty: int, kind: str, memo: str, tick: int) -> None:
        c.execute("INSERT INTO stock_moves(tick, src, dst, good, qty, kind, memo, ts) "
                  "VALUES(?, ?, ?, ?, ?, ?, ?, ?)", (tick, src, dst, good, qty, kind, memo[:500], now_iso()))

    def quantity(self, account: str, good: str) -> int:
        with self._lock:
            row = self._conn.execute("SELECT qty FROM holdings WHERE account = ? AND good = ?",
                                     (account, good)).fetchone()
        return int(row["qty"]) if row else 0

    def holdings(self, account: str) -> dict[str, int]:
        with self._lock:
            rows = self._conn.execute("SELECT good, qty FROM holdings WHERE account = ? AND qty > 0 "
                                      "ORDER BY good", (account,))
            return {r["good"]: int(r["qty"]) for r in rows}

    def move_goods(self, src: str, dst: str, good: str, qty: int, kind: str = "delivery",
                   memo: str = "", tick: int = 0) -> None:
        qty = _positive_int(qty, "Menge")
        if src == dst:
            raise LedgerError("Lieferung an sich selbst ist nicht erlaubt")
        with self._tx() as c:
            self._change_goods(c, src, good, -qty)
            self._change_goods(c, dst, good, qty)
            self._record_move(c, src, dst, good, qty, kind, memo, tick)

    def produce(self, account: str, inputs: dict[str, int], outputs: dict[str, int],
                memo: str = "", tick: int = 0) -> None:
        """Zutaten verbrauchen und Produkte erzeugen – in einem Schritt."""
        with self._tx() as c:
            for good, qty in inputs.items():
                qty = _positive_int(qty, f"Menge {good}")
                self._change_goods(c, account, good, -qty)
                self._record_move(c, account, None, good, qty, "production_input", memo, tick)
            for good, qty in outputs.items():
                qty = _positive_int(qty, f"Menge {good}")
                self._change_goods(c, account, good, qty)
                self._record_move(c, None, account, good, qty, "production_output", memo, tick)

    def consume(self, account: str, good: str, qty: int, memo: str = "", tick: int = 0) -> None:
        qty = _positive_int(qty, "Menge")
        with self._tx() as c:
            self._change_goods(c, account, good, -qty)
            self._record_move(c, account, None, good, qty, "consumption", memo, tick)

    def settle_trade(self, buyer: str, seller: str, good: str, qty: int, price: int,
                     tick: int = 0, memo: str = "") -> None:
        """Handel abwickeln: Geld vom Käufer zum Verkäufer, Ware umgekehrt.

        Wirft InsufficientFunds (Käufer) oder InsufficientGoods (Verkäufer);
        dann ist nichts verändert.
        """
        qty = _positive_int(qty, "Menge")
        price = _positive_int(price, "Preis")
        memo = memo or f"{qty} {good} zu {price}"
        with self._tx() as c:
            self._change_goods(c, seller, good, -qty)
            self._change_goods(c, buyer, good, qty)
            self._record_move(c, seller, buyer, good, qty, "trade", memo, tick)
            self._move_money(c, buyer, seller, qty * price, "trade", memo, tick)

    # --- Abfragen --------------------------------------------------------------
    def transactions(self, limit: int = 50, account: str | None = None) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 1000))
        with self._lock:
            if account:
                rows = self._conn.execute(
                    "SELECT * FROM transactions WHERE src = ? OR dst = ? ORDER BY id DESC LIMIT ?",
                    (account, account, limit))
            else:
                rows = self._conn.execute("SELECT * FROM transactions ORDER BY id DESC LIMIT ?", (limit,))
            return [dict(r) for r in rows]

    def system_history(self, points: int = 120, window: int = 168) -> dict[str, Any]:
        """Geld je Gruppe über alle Ticks und Geldflüsse zwischen den Gruppen in den letzten `window` Ticks."""
        def group(acc: str, kind: str) -> str:
            if acc == "system:zentralbank":
                return "Zentralbank"
            if acc.startswith("system:"):
                return "Staat"
            if acc.startswith("central:"):
                return "Zentralfirmen"
            return {"firm": "Firmen", "households": "Haushalte", "city": "Stadtkassen"}.get(kind, "Sonstige")

        with self._lock:
            groups = {r["id"]: group(r["id"], r["kind"])
                      for r in self._conn.execute("SELECT id, kind FROM accounts")}
            rows = self._conn.execute(
                "SELECT tick, src, dst, SUM(amount) AS amount, COUNT(*) AS n FROM transactions "
                "GROUP BY tick, src, dst ORDER BY tick").fetchall()
        last = rows[-1]["tick"] if rows else 0
        step = max(1, (last + 1) // max(1, points) + 1)
        names = sorted(set(groups.values()))
        now = dict.fromkeys(names, 0)
        ticks: list[int] = []
        series: dict[str, list[int]] = {g: [] for g in names}
        flows: dict[tuple[str, str], list[int]] = {}
        for i, r in enumerate(rows):
            a, b = groups[r["src"]], groups[r["dst"]]
            now[a] -= r["amount"]
            now[b] += r["amount"]
            if r["tick"] > last - window and a != b:
                f = flows.setdefault((a, b), [0, 0])
                f[0] += r["amount"]
                f[1] += r["n"]
            nxt = rows[i + 1]["tick"] if i + 1 < len(rows) else None
            if nxt is None or nxt // step != r["tick"] // step:
                ticks.append(r["tick"])
                for g in names:
                    series[g].append(now[g])
        return {"ticks": ticks, "series": series, "window": window,
                "flows": sorted(({"src": a, "dst": b, "amount": v[0], "count": v[1]}
                                 for (a, b), v in flows.items()), key=lambda f: -f["amount"])}

    def stock_moves(self, limit: int = 50, account: str | None = None) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 1000))
        with self._lock:
            if account:
                rows = self._conn.execute(
                    "SELECT * FROM stock_moves WHERE src = ? OR dst = ? ORDER BY id DESC LIMIT ?",
                    (account, account, limit))
            else:
                rows = self._conn.execute("SELECT * FROM stock_moves ORDER BY id DESC LIMIT ?", (limit,))
            return [dict(r) for r in rows]

    def total_money(self) -> int:
        with self._lock:
            return int(self._conn.execute("SELECT COALESCE(SUM(balance), 0) FROM accounts").fetchone()[0])

    # --- Unterkonten: Vermögen von Familien und Personen (Sicht der Zentralbank) ------
    def sub_replace(self, parent: str, rows: list[dict[str, Any]], parent_balance: int,
                    tick: int = 0) -> None:
        """Den Stand der Unterkonten eines Elternkontos ersetzen.

        rows: {id, kind: household|person, name, household, balance}. Die Summe muss genau
        parent_balance sein (der Saldo, den die Stadt abgeglichen hat), sonst wird nichts gespeichert.
        """
        total = 0
        for r in rows:
            if r["kind"] not in ("household", "person"):
                raise LedgerError(f"Unterkonto {r.get('id')}: unbekannte Art {r['kind']!r}")
            if int(r["balance"]) < 0:
                raise LedgerError(f"Unterkonto {r['id']} ist im Minus")
            total += int(r["balance"])
        if total != int(parent_balance):
            raise LedgerError(f"Unterkonten von {parent}: Summe {total} passt nicht zum Saldo {parent_balance}")
        with self._tx() as c:
            self._require(c, parent)
            c.execute("DELETE FROM sub_accounts WHERE parent = ?", (parent,))
            c.executemany(
                "INSERT INTO sub_accounts(id, parent, kind, name, household, balance, tick) VALUES(?,?,?,?,?,?,?)",
                [(str(r["id"]), parent, r["kind"], str(r["name"])[:120], str(r["household"]),
                  int(r["balance"]), tick) for r in rows])
            c.execute("INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                      (f"sub_balance:{parent}", str(int(parent_balance))))

    def sub_accounts(self, parent: str | None = None, kind: str | None = None,
                     household: str | None = None) -> list[dict[str, Any]]:
        q, args = "SELECT * FROM sub_accounts WHERE 1=1", []
        for col, val in (("parent", parent), ("kind", kind), ("household", household)):
            if val:
                q += f" AND {col} = ?"
                args.append(val)
        with self._lock:
            return [dict(r) for r in self._conn.execute(q + " ORDER BY id", args)]

    def person_wealth(self, person_id: str) -> dict[str, Any]:
        """Taschengeld einer Person plus Verweis auf ihren Haushalt."""
        with self._lock:
            row = self._conn.execute("SELECT * FROM sub_accounts WHERE id = ? AND kind = 'person'",
                                     (person_id,)).fetchone()
        if row is None:
            raise UnknownAccount(person_id)
        return dict(row)

    def family_wealth(self, household_id: str) -> dict[str, Any]:
        """Vermögen einer Familie: Haushaltskonto plus Taschengeld aller Mitglieder."""
        rows = self.sub_accounts(household=household_id)
        hh = next((r for r in rows if r["kind"] == "household"), None)
        if hh is None:
            raise UnknownAccount(household_id)
        members = [r for r in rows if r["kind"] == "person"]
        pockets = sum(r["balance"] for r in members)
        return {"id": household_id, "name": hh["name"], "parent": hh["parent"], "account": hh["balance"],
                "pockets": pockets, "total": hh["balance"] + pockets, "members": members}

    def wealth_overview(self, parent: str | None = None, top: int = 10) -> dict[str, Any]:
        """Vermögen aller Familien und Personen auf einen Blick (reicher zuerst)."""
        rows = self.sub_accounts(parent=parent)
        fam: dict[str, dict[str, Any]] = {}
        for r in rows:
            f = fam.setdefault(r["household"], {"id": r["household"], "name": "", "total": 0, "members": 0})
            f["total"] += r["balance"]
            if r["kind"] == "household":
                f["name"] = r["name"]
            else:
                f["members"] += 1
        persons = [r for r in rows if r["kind"] == "person"]
        top = max(1, min(int(top), 200))
        return {
            "parent": parent, "households": len(fam), "persons": len(persons),
            "total": sum(r["balance"] for r in rows),
            "in_household_accounts": sum(r["balance"] for r in rows if r["kind"] == "household"),
            "in_pockets": sum(r["balance"] for r in persons),
            "richest_families": sorted(fam.values(), key=lambda f: -f["total"])[:top],
            "richest_persons": sorted(persons, key=lambda r: -r["balance"])[:top],
        }

    def sub_check(self) -> list[str]:
        """Prüft, dass die Unterkonten jedes Elternkontos zu dem gemeldeten Saldo passen."""
        problems: list[str] = []
        with self._lock:
            rows = self._conn.execute("SELECT parent, SUM(balance) AS s FROM sub_accounts GROUP BY parent").fetchall()
        for r in rows:
            meta = self.get_meta(f"sub_balance:{r['parent']}")
            if meta is None or int(meta) != r["s"]:
                problems.append(f"Unterkonten von {r['parent']}: Summe {r['s']} passt nicht zu {meta}")
        return problems

    def check_invariants(self) -> list[str]:
        """Prüft die Grundregeln. Leere Liste = alles in Ordnung."""
        problems: list[str] = []
        with self._lock:
            c = self._conn
            total = c.execute("SELECT COALESCE(SUM(balance), 0) FROM accounts").fetchone()[0]
            if total != 0:
                problems.append(f"Summe aller Salden ist {total}, nicht 0")
            for r in c.execute("""
                SELECT a.id, a.balance,
                       COALESCE((SELECT SUM(amount) FROM transactions WHERE dst = a.id), 0)
                     - COALESCE((SELECT SUM(amount) FROM transactions WHERE src = a.id), 0) AS calc
                FROM accounts a"""):
                if r["balance"] != r["calc"]:
                    problems.append(f"Konto {r['id']}: Saldo {r['balance']} passt nicht zu Buchungen ({r['calc']})")
            for r in c.execute("SELECT id, balance FROM accounts WHERE allow_negative = 0 AND balance < 0"):
                problems.append(f"Konto {r['id']} ist im Minus ({r['balance']})")
            for r in c.execute("""
                SELECT h.account, h.good, h.qty,
                       COALESCE((SELECT SUM(qty) FROM stock_moves WHERE dst = h.account AND good = h.good), 0)
                     - COALESCE((SELECT SUM(qty) FROM stock_moves WHERE src = h.account AND good = h.good), 0) AS calc
                FROM holdings h"""):
                if r["qty"] != r["calc"] or r["qty"] < 0:
                    problems.append(f"Lager {r['account']}/{r['good']}: {r['qty']} passt nicht zu Bewegungen ({r['calc']})")
        return problems
