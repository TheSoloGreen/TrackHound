"""Run from backend. Measures real dashboard queries in isolated SQLite."""
import argparse
import asyncio
from datetime import datetime
from pathlib import Path
import statistics
from tempfile import TemporaryDirectory
import time

from sqlalchemy import event, insert
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.api.media import get_dashboard_stats
from app.models.engine import create_database_engine
from app.models.entities import Base, MediaFile, MediaIssue, Show, User


async def measure(count, repeats):
    with TemporaryDirectory() as tmp:
        engine = create_database_engine(f"sqlite+aiosqlite:///{Path(tmp) / 'catalog.db'}")
        now = datetime(2026, 1, 1)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.execute(insert(User), [{"id": i, "plex_username": f"user{i}"} for i in (1, 2)])
            await conn.execute(insert(Show), [
                dict(id=i, user_id=1, title=f"Title {i}", media_type=("tv", "movie", "anime")[i % 3],
                     is_anime=i % 3 == 2) for i in range(1, 301)])
            for start in range(1, count+1, 1000):
                batch = range(start, min(count+1, start+1000))
                await conn.execute(insert(MediaFile), [
                    dict(id=i, user_id=1, show_id=1+i%300, file_path=f"/test/{i}.mkv", filename=f"{i}.mkv",
                         last_modified=now, file_size=1000, issue_evaluation_version=1, has_issues=i%3 == 0,
                         dub_status="missing") for i in batch])
                issues = [dict(media_file_id=i, code=code, severity="error", message="review")
                          for i in batch if i%3 == 0 for code in ("NO_DEFAULT", "MISSING_DUAL_ENGLISH")]
                if issues:
                    await conn.execute(insert(MediaIssue), issues)
        queries = []
        def record(conn, cursor, statement, parameters, context, executemany):
            if statement.lstrip().startswith(("SELECT", "WITH")):
                queries.append((statement, parameters))
        event.listen(engine.sync_engine, "before_cursor_execute", record)
        samples = []
        async with async_sessionmaker(engine)() as db:
            for _ in range(repeats+1):
                queries.clear()
                start = time.perf_counter()
                stats = await get_dashboard_stats(User(id=1), db)
                samples.append((time.perf_counter()-start)*1000)
                assert stats.total_files == count
                assert stats.missing_english_count == stats.missing_dual_audio_count == count // 3
                assert stats.preferred_not_default_count == count // 3
            print(f"{count:,} files | {len(queries)} SELECTs | median {statistics.median(samples[1:]):.1f} ms")
            conn = await db.connection()
            for sql, params in queries:
                if "media_issues" in sql:
                    plan = await conn.exec_driver_sql("EXPLAIN QUERY PLAN " + sql, params)
                    print("  " + " | ".join(dict.fromkeys(row[-1] for row in plan)))
                    break
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("sizes", type=int, nargs="*", default=[1000, 30000, 100000])
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()
    for size in args.sizes:
        asyncio.run(measure(size, args.repeats))
