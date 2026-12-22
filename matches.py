"""Партии на деньги и дуэли: хранятся в базе, чтобы ставки не пропадали при перезапуске."""
import asyncio
import json
import time
from collections import defaultdict

import aiosqlite

from economy import DB_NAME

# Два игрока ходят в одной партии: изменения идут строго по очереди
locks: defaultdict[int, asyncio.Lock] = defaultdict(asyncio.Lock)


async def init_matches(db: aiosqlite.Connection):
    await db.execute("""
        CREATE TABLE IF NOT EXISTS matches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT,
            p1 INTEGER,
            p2 INTEGER,
            stake INTEGER,
            state TEXT,
            updated REAL
        )
    """)
    await db.execute("""
        CREATE TABLE IF NOT EXISTS durak_stats (
            user_id INTEGER PRIMARY KEY,
            games INTEGER DEFAULT 0,
            fools INTEGER DEFAULT 0,
            draws INTEGER DEFAULT 0
        )
    """)
    await db.commit()


def _load(row) -> dict:
    return {"id": row[0], "kind": row[1], "p1": row[2], "p2": row[3], "stake": row[4],
            "state": json.loads(row[5]), "updated": row[6]}


async def _select(where: str, args: tuple) -> list[dict]:
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute(f"SELECT * FROM matches WHERE {where}", args) as cur:
            return [_load(r) for r in await cur.fetchall()]


async def load(match_id: int) -> dict | None:
    rows = await _select("id=?", (match_id,))
    return rows[0] if rows else None


async def find(kind: str, user_id: int) -> dict | None:
    """Своя партия: созданная игроком или та, где он уже играет."""
    for match in await _select("kind=? AND (p1=? OR p2=?)", (kind, user_id, user_id)):
        if match["p1"] == user_id or match["state"].get("status") == "active":
            return match
    return None


async def open_tables(kind: str) -> list[dict]:
    return await _select("kind=? AND p2 IS NULL ORDER BY id LIMIT 10", (kind,))


async def all_of(kind: str) -> list[dict]:
    return await _select("kind=? ORDER BY id", (kind,))


async def seat(match: dict, take_from: int | None = None, refund: int | None = None) -> bool:
    """Сажает за общий стол (списывает ставку) или убирает из-за него (возвращает) вместе с сохранением."""
    async with aiosqlite.connect(DB_NAME) as db:
        if take_from and not await _take(db, take_from, match["stake"]):
            return False
        if refund:
            await db.execute("UPDATE users SET gold=COALESCE(gold,0)+? WHERE user_id=?", (match["stake"], refund))
        match["updated"] = time.time()
        await db.execute(
            "UPDATE matches SET state=?, updated=? WHERE id=?",
            (json.dumps(match["state"]), match["updated"], match["id"]),
        )
        await db.commit()
    return True


async def durak_stats(user_id: int) -> tuple[int, int, int]:
    """(партий, раз в дураках, ничьих)."""
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute("SELECT games, fools, draws FROM durak_stats WHERE user_id=?", (user_id,)) as cur:
            return await cur.fetchone() or (0, 0, 0)


async def _take(db, user_id: int, stake: int) -> bool:
    cur = await db.execute(
        "UPDATE users SET gold=gold-? WHERE user_id=? AND gold>=?", (stake, user_id, stake)
    )
    return cur.rowcount == 1


async def create(kind: str, p1: int, p2: int | None, stake: int, state: dict) -> dict | None:
    """Списывает ставку и создаёт партию. None, если не хватает золота."""
    async with aiosqlite.connect(DB_NAME) as db:
        if not await _take(db, p1, stake):
            return None
        cur = await db.execute(
            "INSERT INTO matches (kind, p1, p2, stake, state, updated) VALUES (?, ?, ?, ?, ?, ?)",
            (kind, p1, p2, stake, json.dumps(state), time.time()),
        )
        await db.commit()
    return await load(cur.lastrowid)


async def join(match: dict, user_id: int) -> bool:
    """Списывает ставку второго игрока и сохраняет начатую партию."""
    async with aiosqlite.connect(DB_NAME) as db:
        if not await _take(db, user_id, match["stake"]):
            return False
        match["p2"], match["updated"] = user_id, time.time()
        await db.execute(
            "UPDATE matches SET p2=?, state=?, updated=? WHERE id=?",
            (user_id, json.dumps(match["state"]), match["updated"], match["id"]),
        )
        await db.commit()
    return True


async def save(match: dict, touch: bool = True):
    if touch:
        match["updated"] = time.time()
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute(
            "UPDATE matches SET stake=?, state=?, updated=? WHERE id=?",
            (match["stake"], json.dumps(match["state"]), match["updated"], match["id"]),
        )
        await db.commit()


async def raise_stake(match: dict, user_id: int) -> bool:
    """Удвоение в блэкджеке."""
    async with aiosqlite.connect(DB_NAME) as db:
        if not await _take(db, user_id, match["stake"]):
            return False
        match["stake"] *= 2
        await db.execute("UPDATE matches SET stake=? WHERE id=?", (match["stake"], match["id"]))
        await db.commit()
    return True


async def finish(match_id: int, payouts: dict[int, int] | None = None, wins: int | None = None,
                 losses: dict[int, int] | None = None,
                 durak: dict[int, tuple[bool, bool]] | None = None) -> bool:
    """Удаляет партию и в той же транзакции раздаёт золото. Второй раз ничего не заплатит."""
    async with aiosqlite.connect(DB_NAME) as db:
        cur = await db.execute("DELETE FROM matches WHERE id=?", (match_id,))
        if cur.rowcount != 1:
            return False
        for user_id, amount in (payouts or {}).items():
            await db.execute("UPDATE users SET gold=COALESCE(gold,0)+? WHERE user_id=?", (amount, user_id))
        for user_id, amount in (losses or {}).items():
            await db.execute("UPDATE users SET gold=MAX(0, gold-?) WHERE user_id=?", (amount, user_id))
        for user_id, (fool, draw) in (durak or {}).items():
            await db.execute(
                "INSERT INTO durak_stats (user_id, games, fools, draws) VALUES (?, 1, ?, ?) "
                "ON CONFLICT(user_id) DO UPDATE SET games=games+1, fools=fools+excluded.fools, "
                "draws=draws+excluded.draws",
                (user_id, int(fool), int(draw)),
            )
        if wins:
            await db.execute("UPDATE users SET pvp_wins=COALESCE(pvp_wins,0)+1 WHERE user_id=?", (wins,))
        await db.commit()
    return True
