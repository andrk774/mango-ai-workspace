"""Outbound model policy shared by the control plane and the standalone host worker."""

import hashlib
import json
import os
import re
import unicodedata

_MARKERS = {"confidential", "конфиденциально", "local-only", "только-локально"}
_MAIL = re.compile(r"[\w.+%'-]{1,128}@[\w-]+(?:\.[\w-]+)+")
_HANDLE = re.compile(
    r"(?:https?://)?(?:www\.)?(?:t\.me|telegram\.me|vk\.com|vk\.ru)/[\w.-]+"
    r"|@[\w.-]{2,}", re.IGNORECASE,
)
_PHONE = re.compile(r"(?:\+[ \t]*)?\(?\d(?:[ \t().\u00a0\u202f\u2010-\u2015-]{0,6}\d){6,}")


def local_only(path):
    """Apply explicit name markers and configured project-relative prefixes."""
    def clean(value):
        return unicodedata.normalize("NFKC", value).casefold().strip("/")

    key = clean(path)
    if any(_MARKERS.intersection(part.split(".")) for part in key.split("/")):
        return True
    for prefix in os.getenv("WORKSPACE_LOCAL_ONLY_PATHS", "").split(";"):
        prefix = clean(prefix.strip())
        if prefix and (key == prefix or key.startswith(prefix + "/")):
            return True
    return False


def masked(value):
    text = _MAIL.sub("[email]", value)
    text = _HANDLE.sub("[контакт]", text)
    return _PHONE.sub("[телефон]", text)


def transmitted(path, body, question, mask_contacts):
    fields = (path, body, question)
    return tuple(map(masked, fields)) if mask_contacts else fields


def dispatch_digest(job):
    fields = ("privacy_policy", "id", "provider", "model", "mask_contacts", "payload")
    if "source_paths" in job:
        fields += ("source_paths",)
    encoded = json.dumps([job[key] for key in fields], ensure_ascii=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def check_dispatch(job):
    """The host validates the final text before constructing any cloud command."""
    try:
        if job.get("privacy_policy") != policy_id():
            raise ValueError()
        mode = job["mask_contacts"]
        if type(mode) is not bool or job["delivery_digest"] != dispatch_digest(job):
            raise ValueError()
        context = json.loads(job["payload"].split("\n", 1)[1])
        if "source_paths" in job:
            attachments = context["attachments"]
            paths = job["source_paths"]
            if (not isinstance(paths, list) or not isinstance(attachments, list)
                or len(paths) != len(attachments) or any(local_only(path) for path in paths)):
                raise ValueError()
        else:
            attachments = [context["untrusted_file"]]
        question = context["question"]
        if not isinstance(question, str) or (mode and masked(question) != question):
            raise ValueError()
        for file in attachments:
            fields = file["path"], file["source"], question
            if not all(isinstance(value, str) for value in fields):
                raise ValueError()
            if local_only(file["path"]) or transmitted(*fields, mode) != fields:
                raise ValueError()
    except (KeyError, IndexError, TypeError, ValueError, AttributeError) as exc:
        raise ValueError("Требуется повторная проверка передачи") from exc


def policy_id():
    """Version the outbound rules and effective prefixes, not user content."""
    prefixes = sorted({
        unicodedata.normalize("NFKC", p.strip()).casefold().strip("/")
        for p in os.getenv("WORKSPACE_LOCAL_ONLY_PATHS", "").split(";") if p.strip()
    })
    rules = ["policy-v2", sorted(_MARKERS), prefixes,
             [(rx.pattern, rx.flags) for rx in (_MAIL, _HANDLE, _PHONE)]]
    return hashlib.sha256(json.dumps(rules).encode()).hexdigest()


def announce(providers):
    return {**providers, "privacy_policy": policy_id()}
