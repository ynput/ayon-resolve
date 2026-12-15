from ayon_core.pipeline import (
    InventoryAction,
    registered_host,
)
from ayon_core.pipeline.load import LoadContext

from ayon_resolve.api import lib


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
        items = [
            load_context.container_from_host_record(container)
            for container in containers
        ]
        items = [item for item in items if item is not None]
        media_pool_items = lib.get_media_pool_items_by_id(
            item.scene_identifier for item in items
        )
        unused = []
        for item in items:
            media_pool_item = media_pool_items.get(item.scene_identifier)
            if media_pool_item is None:
                continue
            usage = int(media_pool_item.GetClipProperty("Usage"))
            name = media_pool_item.GetName()
            if usage == 0:
                print(f"Removing {name}")
                item.transient_data["item"] = media_pool_item
                unused.append(item)
            else:
                print(f"Keeping {name} with usage: {usage}")

        if not unused:
            return False
        result = load_context.remove_containers(unused)
        for item_result in result.errors:
            print(f"Failed to remove {item_result.item.label}:"
                  f" {item_result.error}")
        return True
