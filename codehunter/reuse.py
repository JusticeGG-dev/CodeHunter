"""Bounded reuse of engine output for exact RGB frames within one scan."""
from collections import OrderedDict


class PixelReuseCache:
    MAX_ENTRIES = 128

    def __init__(self, budget_bytes):
        self.budget_bytes = budget_bytes
        self.entries = OrderedDict()
        self.retained_bytes = 0

    def clear(self):
        self.entries.clear()
        self.retained_bytes = 0

    def resolve(self, image, submit):
        retained = image.width * image.height * 3
        if retained > self.budget_bytes:
            return submit(image), True

        key = (image.size, image.tobytes())
        if (work := self.entries.get(key)) is not None:
            self.entries.move_to_end(key)
            return work, False

        while (self.retained_bytes + retained > self.budget_bytes or
               len(self.entries) >= self.MAX_ENTRIES):
            evicted, _ = self.entries.popitem(last=False)
            self.retained_bytes -= len(evicted[1])
        work = submit(image)
        self.entries[key] = work
        self.retained_bytes += retained
        return work, True
