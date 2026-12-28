class Node:
    def __init__(self, label):
        self.label = label
        self.children = {}
        self.workers = set()


class RadixTree:
    def __init__(self):
        self.root = Node("")

    def insert(self, text, worker):
        curr_node = self.root
        curr_node.workers.add(worker)
        i = 0

        while i < len(text):
            child_node = curr_node.children.get(text[i])

            if child_node is None:
                curr_node.children[text[i]] = Node(text[i:])
                curr_node.children[text[i]].workers.add(worker)
                break

            match_length = common_prefix_len(text[i:], child_node.label)

            if match_length == len(child_node.label):
                child_node.workers.add(worker)
                i += match_length
                curr_node = child_node
            else:
                new_node = Node(child_node.label[0:match_length])
                new_node.workers = child_node.workers.copy()

                child_node.label = child_node.label[match_length:]
                new_node.children[child_node.label[0]] = child_node

                curr_node.children[text[i]] = new_node

    def match(self, text):
        curr_node = self.root
        last_seen = set()
        i = 0

        while i < len(text):
            child_node = curr_node.children.get(text[i])

            if child_node is None:
                return (i, last_seen.copy())

            match_length = common_prefix_len(text[i:], child_node.label)

            i += match_length
            last_seen = child_node.workers

            if match_length == len(child_node.label):
                curr_node = child_node
            else:
                break

        return (i, last_seen.copy())



def common_prefix_len(a, b):
    i = 0

    while i < len(a) and i < len(b):
        if a[i] != b[i]:
            break
        i += 1

    return i
