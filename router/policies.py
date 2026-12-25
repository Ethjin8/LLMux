class RoundRobin:
    def __init__(self, workers):
        self.index = 0
        self.workers = workers

    def pick(self, body):
        n = len(self.workers)
        curr_worker = self.workers[self.index % n]

        self.index += 1
        return curr_worker
