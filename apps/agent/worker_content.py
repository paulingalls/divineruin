"""Change the worker's release between complete polling passes."""

import asyncio
import logging

import db
from production_preflight import DEADLINE, PreflightError, load_catalogs

logger = logging.getLogger("divineruin.async_worker")


class WorkerContent:
    def __init__(self, active: db.ContentHandle, *, strict: bool) -> None:
        self.active = active
        self.strict = strict
        self.whole = True

    @classmethod
    async def start(cls, *, strict: bool) -> "WorkerContent":
        active = await db.open_content_handle()
        db.use_content_handle(active)
        await load_catalogs("worker", require_nonempty=strict)
        return cls(active, strict=strict)

    async def _load(self) -> None:
        async with asyncio.timeout(DEADLINE):
            await load_catalogs("worker", require_nonempty=self.strict)

    async def refresh(self) -> bool:
        release_id = self.active.release_id
        candidate = None
        try:
            async with asyncio.timeout(DEADLINE):
                release_id = await db.latest_content_release()
            if release_id == self.active.release_id:
                if not self.whole:
                    await self._load()
                    self.whole = True
                self.active.check()
                return True
            async with asyncio.timeout(DEADLINE):
                candidate = await db.open_content_handle(release_id)
            db.use_content_handle(candidate)
            self.whole = False
            await self._load()
            candidate.check()
        except Exception as error:
            db.use_content_handle(self.active)
            if candidate is not None:
                await candidate.close()
            diagnostic = str(error) if isinstance(error, PreflightError) else type(error).__name__
            if not self.whole:
                try:
                    await self._load()
                    self.whole = True
                except Exception as restore_error:
                    restore = (
                        str(restore_error)
                        if isinstance(restore_error, PreflightError)
                        else type(restore_error).__name__
                    )
                    diagnostic += f"; could not restore release {self.active.release_id}: {restore}"
            logger.error("Content refresh failed for release %s: %s", release_id, diagnostic)
            try:
                self.active.check()
            except Exception:
                return False
            return self.whole
        except asyncio.CancelledError:
            db.use_content_handle(self.active)
            if candidate is not None:
                await candidate.close()
            raise
        previous, self.active = self.active, candidate
        self.whole = True
        await previous.close()
        return True
