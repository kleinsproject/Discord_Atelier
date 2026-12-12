"""One workshop visit. Raw model responses stay in memory only."""
import json
from datetime import datetime


def memo_text(value):
    if isinstance(value, (dict, list)) and value:
        return json.dumps(value, ensure_ascii=False)
    return value.strip() if isinstance(value, str) else ""


def local_workshop_format(materials):
    """Constrain small models to this turn's actions. The executor still verifies every argument."""
    fields = {
        "read": ("files",), "draft": ("text",), "next": ("content",), "skip": (),
        "write": ("mode", "path", "text"), "web": ("url",), "search": ("channel",),
        "reference": ("folder",),
    }
    optional = {"write": ("old", "next"), "web": ("values",),
                "search": ("query", "author_id", "before", "around")}
    string = {"type": "string"}
    types = {"text": {"type":"string", "maxLength":1200},
             "progress":{"type":"string", "maxLength":800}, "handoff":{"type":"string", "maxLength":600},
             "files": {"type":"array", "items":string, "minItems":1, "maxItems":3},
             "mode": {"enum":["create", "append", "replace"]}, "start":{"type":"integer"},
             "count":{"type":"integer"}, "values":{"type":"object", "additionalProperties":string}}
    choices = []
    for action in materials.get("allowed_actions", ()):
        final = action in ("write", "skip", "next")
        variants = [(fields[action], optional.get(action, ()))]
        if action == "reference":
            variants = [(("folder",), ("pattern", "query")), (("path",), ("start", "count"))]
        for args, extras in variants:
            required = ["action", *args, "handoff" if final else "progress"]
            props = {"action":{"enum":[action]}}
            for name in [*required[1:], *extras, *(["reflection"] if final else [])]:
                props[name] = types.get(name, string)
            choices.append({"type":"object", "properties":props, "required":required, "additionalProperties":False})
    schema = {"anyOf":choices} if choices else {
        "type":"object", "properties":{"idea":string}, "required":["idea"], "additionalProperties":False}
    return {"format":{"type":"json_schema", "name":"workshop_action", "schema":schema}}


class WorkshopThread:
    def __init__(self):
        self.items = []
        self.refresh = True
        self.previous_action = None

    def update(self, materials):
        if self.refresh:
            update = dict(materials)
            # Restore the current draft and directory, not several pages already compacted.
            if self.previous_action is not None:
                update["results"] = [] if self.previous_action == "draft" else materials["results"][-1:]
        else:
            # The response already contains the action (including any new draft).
            update = {k: materials[k] for k in ("turn", "remaining", "allowed_actions", "web_remaining")
                      if k in materials}
            if self.previous_action != "draft":
                update["results"] = materials["results"][-1:]
        update.setdefault("phase", "work")
        update["current_time"] = datetime.now().astimezone().isoformat(timespec="seconds")
        return update

    def request(self, materials):
        message = {"role": "user", "content": json.dumps(self.update(materials), ensure_ascii=False)}
        return dict(input=[*self.items, message], include=["reasoning.encrypted_content"],
                    context_management=[{"type":"compaction", "compact_threshold":24000}])

    def accept(self, inputs, response, action):
        self.previous_action = action
        self.refresh = action is None  # idea -> first work turn needs the full directory
        self.items = [*inputs, *response.output]
        for index in range(len(response.output) - 1, -1, -1):
            if response.output[index].type == "compaction":
                # The encrypted item supersedes everything before it.
                self.items = response.output[index:]
                self.refresh = True
                break


class ChatWorkshopThread(WorkshopThread):
    """Replay chat messages up to a bounded window, then refresh from the working note."""

    def __init__(self, provider):
        super().__init__()
        self.provider = provider
        self.progress = ""
        self.limit = 12000 if provider in ("local", "lmstudio") else 32000

    def request(self, materials):
        update = self.update(materials)
        if self.items and (len(self.items) >= 16 or
                           sum(len(m["content"]) for m in self.items) + len(json.dumps(update, ensure_ascii=False)) > self.limit):
            self.items = []
            self.refresh = True
            update = self.update(materials)
            if self.progress:
                update["progress"] = self.progress
            elif self.previous_action:
                update["results"] = materials["results"]
        message = {"role": "user", "content": json.dumps(update, ensure_ascii=False)}
        return {"input": [*self.items, message]}

    def accept(self, inputs, response, action):
        self.previous_action = action
        self.refresh = action is None
        message = {"role": "assistant", "content": response.output_text}
        if self.provider == "gemini":
            extra = getattr(response.output[0], "message", {}).get("extra_content")
            if extra:
                message["extra_content"] = extra
        self.items = [*inputs, message]
        result = json.loads(response.output_text)
        progress = memo_text(result.get("progress"))
        if progress:
            self.progress = progress[:800]
