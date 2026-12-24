from ayon_core.pipeline import (
    InventoryAction,
    registered_host,
)
from ayon_core.pipeline.load import LoadContext


class RemoveUnusedMedia(InventoryAction):

    label = "Remove Unused Selected Media"
    icon = "trash"

    @staticmethod
    def is_compatible(container):
        return (
            container.get("loader") == "LoadMedia"
        )

    def process(self, containers):
        load_context = LoadContext(registered_host())
        listed = load_context.get_containers()
        unused = []
        for container in containers:
            media_pool_item = container["_item"]
            usage = int(media_pool_item.GetClipProperty("Usage"))
            name = media_pool_item.GetName()
            if usage == 0:
                print(f"Removing {name}")
                unused.append(listed[media_pool_item.GetUniqueId()])
            else:
                print(f"Keeping {name} with usage: {usage}")

        if not unused:
            return False
        result = load_context.remove_containers(unused)
        for item_result in result.errors:
            print(f"Failed to remove {item_result.item.label}:"
                  f" {item_result.error}")
        return True
