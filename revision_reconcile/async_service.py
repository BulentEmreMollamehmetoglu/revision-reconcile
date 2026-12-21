"""Bounded asyncio client-facing service on thread-isolated SQLite operations."""
import asyncio
class AsyncLedger:
    def __init__(self,ledger,limit=8):
        if type(limit) is not int or not 1<=limit<=64: raise ValueError("limit must be 1..64")
        self.ledger=ledger
        self.capacity=asyncio.Semaphore(limit)
    async def _call(self,func,*args,**kwargs):
        # Cancellation cannot stop an in-flight SQLite transaction. Retain the slot
        # until work finishes; callers can retry with the same operation ID.
        async with self.capacity:
            task=asyncio.create_task(asyncio.to_thread(func,*args,**kwargs))
            try:return await asyncio.shield(task)
            except asyncio.CancelledError:
                await asyncio.shield(task)
                raise
    async def sync(self,*args,**kwargs):return await self._call(self.ledger.sync,*args,**kwargs)
    async def show(self,*args,**kwargs):return await self._call(self.ledger.show,*args,**kwargs)
    async def review(self,*args,**kwargs):return await self._call(self.ledger.review,*args,**kwargs)
