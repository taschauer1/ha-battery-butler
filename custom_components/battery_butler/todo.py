"""To-do list "Batterien": one item per battery type to buy, filled by the weekly shopping list. Items can be ticked
off, edited, added and deleted like in any list; the manager keeps them in its store."""

from __future__ import annotations

from homeassistant.components.todo import TodoItem, TodoItemStatus, TodoListEntity, TodoListEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import BatteryButlerConfigEntry
from .entity import ButlerEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: BatteryButlerConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities([BatteryTodo(entry.runtime_data)])


class BatteryTodo(ButlerEntity, TodoListEntity):
    _attr_translation_key = "shopping"
    _attr_icon = "mdi:battery-plus-variant"
    _attr_supported_features = (
        TodoListEntityFeature.CREATE_TODO_ITEM
        | TodoListEntityFeature.UPDATE_TODO_ITEM
        | TodoListEntityFeature.DELETE_TODO_ITEM
        | TodoListEntityFeature.SET_DESCRIPTION_ON_ITEM
    )

    def __init__(self, manager) -> None:
        super().__init__(manager, "shopping")
        self.entity_id = "todo.akku_butler_batterien"

    @property
    def todo_items(self) -> list[TodoItem]:
        return [
            TodoItem(
                uid=i["uid"], summary=i["summary"], description=i.get("description") or None,
                status=TodoItemStatus.COMPLETED if i["status"] == "completed" else TodoItemStatus.NEEDS_ACTION,
            )
            for i in self.manager.todo
        ]

    async def async_create_todo_item(self, item: TodoItem) -> None:
        self.manager.todo.append({
            "uid": f"manual-{int(dt_util.utcnow().timestamp() * 1000)}", "type": item.summary or "", "count": 0,
            "summary": item.summary or "", "description": item.description or "", "status": "needs_action",
            "completed": None, "auto": False,
        })
        self._changed()

    async def async_update_todo_item(self, item: TodoItem) -> None:
        for i in self.manager.todo:
            if i["uid"] != item.uid:
                continue
            if item.summary is not None and item.summary != i["summary"]:
                i["summary"] = item.summary
                i["auto"] = False  # renamed by hand: the weekly run leaves it alone
            if item.description is not None:
                i["description"] = item.description
            if item.status is not None:
                done = item.status == TodoItemStatus.COMPLETED
                if done and i["status"] != "completed":
                    i["completed"] = dt_util.utcnow().isoformat()
                elif not done:
                    i["completed"] = None
                i["status"] = "completed" if done else "needs_action"
        self._changed()

    async def async_delete_todo_items(self, uids: list[str]) -> None:
        self.manager.todo = [i for i in self.manager.todo if i["uid"] not in uids]
        self._changed()

    def _changed(self) -> None:
        self.manager.save()
        self.async_write_ha_state()
