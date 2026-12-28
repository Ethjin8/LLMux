from router.radix_tree import RadixTree


class RoundRobin:
    def __init__(self, workers):
        self.index = 0
        self.workers = workers

    def pick(self, body):
        n = len(self.workers)
        curr_worker = self.workers[self.index % n]

        self.index += 1
        return curr_worker


def prompt_text(messages):
    res = []

    for message in messages:
        res.append(f"{message['role']}: {message['content']}\n")

    return "".join(res)


class CacheAware:
    def __init__(self, workers, threshold=0.4):
        self.radix_tree = RadixTree()
        self.round_robin = RoundRobin(workers)
        self.threshold = threshold

    def pick(self, body):
        message = prompt_text(body.get("messages", []))

        count, matched_workers = self.radix_tree.match(message)

        if matched_workers and len(message) != 0 and count / len(message) > self.threshold:
            curr_worker = min(matched_workers)      # ensure consistency, always choose smallest worker
        else:
            curr_worker = self.round_robin.pick(message)

        self.radix_tree.insert(message, curr_worker)

        return curr_worker


