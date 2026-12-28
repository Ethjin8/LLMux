class Node:
    def __init__(self, label):
        self.label = label      # this node's chunk of text
        self.children = {}      # maps (child node label's first char) --> child node
        self.workers = set()    # workers that were sent text passing through this node


class RadixTree:
    def __init__(self):
        self.root = Node("")

    def insert(self, text, worker):
        curr_node = self.root
        curr_node.workers.add(worker)
        i = 0

        while i < len(text):
            child_node = curr_node.children.get(text[i])

            # Case 1: beginning of remaining text is not present
            if child_node is None:
                curr_node.children[text[i]] = Node(text[i:])
                curr_node.children[text[i]].workers.add(worker)
                break

            match_length = common_prefix_len(text[i:], child_node.label)

            # Case 2: part of remaining text matches completely with child node's label
            if match_length == len(child_node.label):
                child_node.workers.add(worker)
                i += match_length
                curr_node = child_node

            # Case 3: remaining text partially matches with child node's label
            else:
                # Split the tree
                new_node = Node(child_node.label[0:match_length])       # New parent node's label is the first part of child node's label
                new_node.workers = child_node.workers.copy()

                child_node.label = child_node.label[match_length:]      # Child node's label gets rewritten
                new_node.children[child_node.label[0]] = child_node     # Child node moves below the new parent node

                curr_node.children[text[i]] = new_node                  # New parent node moves below the current node

    def match(self, text):
        curr_node = self.root
        last_seen = set()   # workers on last node reached
        i = 0               # number of chars in text that have matched so far

        while i < len(text):
            child_node = curr_node.children.get(text[i])

            # Case 1: no child starts with next character
            if child_node is None:
                return (i, last_seen.copy())

            match_length = common_prefix_len(text[i:], child_node.label)

            i += match_length
            last_seen = child_node.workers

            # Case 2: complete match w/ child node's label, continue moving down
            if match_length == len(child_node.label):
                curr_node = child_node

            # Case 3: only part of the child's label matches, so stop here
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
