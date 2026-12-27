import asyncio
from weakref import WeakValueDictionary


# One thing at a time for each user; a lock lives while someone holds it or waits for it
class UserLocks:
    def __init__(self) -> None:
        self.locks: WeakValueDictionary[int, asyncio.Lock] = WeakValueDictionary()

    def __call__(self, user_id: int) -> asyncio.Lock:
        lock = self.locks.get(user_id)
        if lock is None:
            lock = self.locks[user_id] = asyncio.Lock()
        return lock
