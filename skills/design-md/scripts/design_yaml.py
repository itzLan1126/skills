"""The PyYAML half of design_md_impl.py, imported only for documents its quick reader leaves alone."""
import yaml


class DuplicateKeyLoader(yaml.SafeLoader):
    """SafeLoader that drops repeated mapping keys (the first one wins) and records them as (path, line).

    `seen_top` is shared across the blocks of one DESIGN.md, so a top-level key repeated in another block is a
    duplicate too. Merge keys (<<: *base) are not duplicates.
    """

    def __init__(self, source, first_line, seen_top, duplicates):
        super().__init__(source)
        self.first_line, self.seen_top, self.duplicates = first_line, seen_top, duplicates

    def construct_document(self, node):
        self.drop_duplicates(node, '', set(), top=True)
        return super().construct_document(node)

    def drop_duplicates(self, node, prefix, visited, top=False):
        if id(node) in visited:  # aliases share nodes; an alias cycle is reported later by flatten()
            return
        visited.add(id(node))
        children = node.value if isinstance(node, yaml.SequenceNode) else []
        if isinstance(node, yaml.MappingNode):
            keys, kept = (self.seen_top if top else set()), []
            for key_node, value_node in node.value:
                path = prefix
                if isinstance(key_node, yaml.ScalarNode) and key_node.tag != 'tag:yaml.org,2002:merge':
                    path = f'{prefix}.{key_node.value}' if prefix else key_node.value
                    if key_node.value in keys:
                        self.duplicates.append((path, self.first_line + key_node.start_mark.line))
                        continue
                    keys.add(key_node.value)
                kept.append((key_node, value_node))
                # A merge source (<<) is not the document root even at the top, so its keys never enter seen_top
                self.drop_duplicates(value_node, path, visited)
            node.value = kept
        for child in children:
            self.drop_duplicates(child, prefix, visited)
