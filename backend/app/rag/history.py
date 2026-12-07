import json
import os
import time
from datetime import datetime, timezone
from typing import List, Dict, Any, Optional
from collections import defaultdict
from app.core.config import settings, get_default_domain

class SessionManager:
    def __init__(self, storage_dir: Optional[str] = None):
        self._sessions: Dict[str, Dict[str, Any]] = {}
        self._meta_cache: Optional[List[Dict[str, Any]]] = None
        self.max_history_size = settings.llm_chat_history_size
        base_dir = storage_dir or settings.storage_dir
        self.storage_path = os.path.join(base_dir, "sessions")
        os.makedirs(self.storage_path, exist_ok=True)
        
    def _get_file_path(self, session_id: str) -> str:
        # Prevent path traversal
        safe_id = os.path.basename(session_id)
        return os.path.join(self.storage_path, f"{safe_id}.json")
        
    def start_session(self) -> str:
        import uuid
        return str(uuid.uuid4())

    def _now_iso(self) -> str:
        return datetime.now(timezone.utc).isoformat()

    def _load_session_data(self, session_id: str) -> Dict[str, Any]:
        path = self._get_file_path(session_id)
        if os.path.exists(path):
            try:
                from app.security.crypto import decrypt_bytes
                with open(path, "rb") as f:
                    raw_bytes = f.read()
                decrypted = decrypt_bytes(raw_bytes, allow_passthrough=True)
                raw = json.loads(decrypted.decode("utf-8"))
                if isinstance(raw, list):
                    # Backward compatibility for legacy raw turn lists
                    return {
                        "id": session_id,
                        "title": (raw[0]["content"][:60] if raw and "content" in raw[0] else "Conversation"),
                        "domain": get_default_domain(),
                        "legacy_unverified": True,
                        "created_at": self._now_iso(),
                        "updated_at": self._now_iso(),
                        "messages": raw
                    }
                elif isinstance(raw, dict):
                    if not raw.get("domain"):
                        raw["legacy_unverified"] = True
                    return raw
            except Exception:
                pass
        return {
            "id": session_id,
            "title": "New Conversation",
            "domain": get_default_domain(),
            "is_new": True,
            "created_at": self._now_iso(),
            "updated_at": self._now_iso(),
            "messages": []
        }

    def session_exists(self, session_id: str) -> bool:
        """Return True if a session has persisted state on disk or non-new state in memory."""
        if os.path.exists(self._get_file_path(session_id)):
            return True
        cached = self._sessions.get(session_id)
        return bool(isinstance(cached, dict) and not cached.get("is_new") and (cached.get("messages") or cached.get("domain_verified")))

    def _save_session_data(self, session_data: Dict[str, Any]):
        session_id = session_data.get("id", "default")
        path = self._get_file_path(session_id)
        try:
            from app.security.crypto import encrypt_bytes
            json_str = json.dumps(session_data, indent=2, ensure_ascii=False)
            raw_bytes = json_str.encode("utf-8")
            to_write = encrypt_bytes(raw_bytes) if getattr(settings, "encryption_enabled", True) else raw_bytes
            with open(path, "wb") as f:
                f.write(to_write)
            self._meta_cache = None
        except Exception:
            pass

    def get_session(self, session_id: str) -> Dict[str, Any]:
        if session_id not in self._sessions or not self._sessions[session_id].get("messages"):
            loaded = self._load_session_data(session_id)
            if loaded.get("messages") or session_id not in self._sessions:
                self._sessions[session_id] = loaded
        return self._sessions[session_id]

    def list_sessions(self, domain: Optional[str] = None) -> List[Dict[str, Any]]:
        now = time.time()
        if self._meta_cache is not None and getattr(self, "_meta_cache_time", 0) > now - 5:
            if domain:
                return [s for s in self._meta_cache if (s.get("domain") or "pharmacy") == domain]
            return list(self._meta_cache)

        sessions_meta = []
        if not os.path.exists(self.storage_path):
            return []

        for fname in os.listdir(self.storage_path):
            if not fname.endswith(".json"):
                continue
            session_id = fname[:-5]
            data = self._sessions.get(session_id) or self._load_session_data(session_id)
            if not data or not data.get("messages"):
                continue

            msgs = data.get("messages", [])
            last_msg = msgs[-1]["content"] if msgs and "content" in msgs[-1] else ""
            if len(last_msg) > 120:
                last_msg = last_msg[:120] + "..."

            sessions_meta.append({
                "id": data.get("id", session_id),
                "title": data.get("title", "Conversation"),
                "domain": data.get("domain", get_default_domain()),
                "created_at": data.get("created_at", self._now_iso()),
                "updated_at": data.get("updated_at", self._now_iso()),
                "message_count": len(msgs),
                "last_message": last_msg
            })

        # Sort by updated_at descending
        sessions_meta.sort(key=lambda s: s.get("updated_at", ""), reverse=True)
        self._meta_cache = sessions_meta
        self._meta_cache_time = now
        if domain:
            return [s for s in sessions_meta if (s.get("domain") or "pharmacy") == domain]
        return sessions_meta

    def save_session(
        self,
        session_id: str,
        messages: List[Dict[str, Any]],
        domain: Optional[str] = None,
        title: Optional[str] = None,
        selected_file_ids: Optional[List[str]] = None
    ) -> Dict[str, Any]:
        curr = self.get_session(session_id)
        curr.pop("is_new", None)
        curr.pop("legacy_unverified", None)
        curr["id"] = session_id
        effective_domain = domain or curr.get("domain", get_default_domain())
        curr["domain"] = effective_domain
        if domain:
            curr["domain_verified"] = True

        # Preserve server-managed scope and intent_state metadata on messages
        # when the frontend syncs its UI message list via /save.
        existing_msgs = curr.get("messages") or []
        preserved_by_id: Dict[str, Dict[str, Any]] = {}
        preserved_by_pair: Dict[tuple, List[Dict[str, Any]]] = defaultdict(list)
        for em in existing_msgs:
            if not isinstance(em, dict):
                continue
            eid = em.get("id")
            if eid:
                preserved_by_id[str(eid)] = em
            key = (em.get("role"), str(em.get("content", "")).strip())
            preserved_by_pair[key].append(em)

        merged_messages: List[Dict[str, Any]] = []
        for incoming in messages:
            if not isinstance(incoming, dict):
                merged_messages.append(incoming)
                continue
            msg_copy = dict(incoming)
            match = None
            inc_id = msg_copy.get("id")
            if inc_id and str(inc_id) in preserved_by_id:
                match = preserved_by_id[str(inc_id)]
            else:
                key = (msg_copy.get("role"), str(msg_copy.get("content", "")).strip())
                bucket = preserved_by_pair.get(key)
                if bucket:
                    match = bucket.pop(0)
            if match:
                for meta_key in ("scope", "intent_state"):
                    if msg_copy.get(meta_key) is None and match.get(meta_key) is not None:
                        msg_copy[meta_key] = match[meta_key]
            merged_messages.append(msg_copy)

        curr["messages"] = merged_messages
        curr["updated_at"] = self._now_iso()
        if selected_file_ids is not None:
            curr["selected_file_ids"] = selected_file_ids

        if title and title.strip():
            curr["title"] = title.strip()
        elif curr.get("title") in ("New Conversation", "Conversation", "", None):
            first_user_msg = next((m.get("content", "") for m in messages if m.get("role") == "user"), "")
            if first_user_msg:
                curr["title"] = first_user_msg.strip()[:60]
            else:
                curr["title"] = "Conversation"

        self._sessions[session_id] = curr
        self._save_session_data(curr)
        return curr

    @staticmethod
    def scope_signature(
        file_ids: Optional[List[str]] = None,
        source_files: Optional[List[str]] = None,
    ) -> Optional[str]:
        """Return a canonical string representing the selected source scope, or None if unscoped."""
        parts: List[str] = []
        if file_ids:
            parts.extend(f"id:{str(x).strip()}" for x in sorted(set(file_ids)) if str(x).strip())
        if source_files:
            parts.extend(f"sf:{str(x).strip()}" for x in sorted(set(source_files)) if str(x).strip())
        return "|".join(parts) if parts else None

    def append_turn(
        self,
        session_id: str,
        role: str,
        content: str,
        domain: Optional[str] = None,
        route: Optional[str] = None,
        sources: Optional[List[Any]] = None,
        timing: Optional[float] = None,
        scope: Optional[str] = None,
        intent_state: Optional[Dict[str, Any]] = None,
    ):
        curr = self.get_session(session_id)
        curr.pop("is_new", None)
        curr.pop("legacy_unverified", None)
        msg_obj: Dict[str, Any] = {
            "id": f"{int(time.time() * 1000)}-{role}",
            "role": role,
            "content": content,
            "timestamp": self._now_iso()
        }
        if route:
            msg_obj["route"] = route
        if sources:
            msg_obj["sources"] = sources
        if timing is not None:
            msg_obj["timing"] = timing
        if scope is not None:
            msg_obj["scope"] = scope
        if intent_state is not None:
            msg_obj["intent_state"] = intent_state

        if "messages" not in curr:
            curr["messages"] = []
        curr["messages"].append(msg_obj)
        curr["updated_at"] = self._now_iso()
        if domain:
            curr["domain"] = domain
            curr["domain_verified"] = True
        if scope is not None:
            curr["last_scope"] = scope
        if intent_state is not None:
            curr["last_intent_state"] = {"scope": scope, "state": intent_state}

        # Auto-set title from first user message if needed
        if curr.get("title") in ("New Conversation", "Conversation", "", None) and role == "user":
            curr["title"] = content.strip()[:60]

        self._sessions[session_id] = curr
        self._save_session_data(curr)

    def get_last_intent_state(self, session_id: str, scope: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Return the last persisted structured intent state if it matches the active scope."""
        curr = self.get_session(session_id)
        entry = curr.get("last_intent_state")
        if isinstance(entry, dict):
            if scope is None or entry.get("scope") == scope:
                state = entry.get("state")
                if isinstance(state, dict):
                    return state
            return None
        for m in reversed(curr.get("messages", [])):
            if not isinstance(m, dict):
                continue
            m_scope = m.get("scope")
            if scope is not None and m_scope is not None and m_scope != scope:
                return None
            if isinstance(m.get("intent_state"), dict):
                if scope is None or m_scope == scope:
                    return m["intent_state"]
        return None

    def get_last_scope(self, session_id: str) -> Optional[str]:
        """Return the scope signature recorded on the most recent turn in this session."""
        curr = self.get_session(session_id)
        if curr.get("last_scope") is not None:
            return curr.get("last_scope")
        for m in reversed(curr.get("messages", [])):
            if isinstance(m, dict) and m.get("scope") is not None:
                return m.get("scope")
        return None

    def get_history(self, session_id: str, scope: Optional[str] = None) -> List[Dict[str, str]]:
        curr = self.get_session(session_id)
        msgs = curr.get("messages", [])

        # When a scope is provided, only carry turns since the most recent scope switch
        # so prior-source entities/dates never leak into a newly selected file/database.
        if scope is not None:
            scoped_msgs: List[Dict[str, Any]] = []
            for m in reversed(msgs):
                if not isinstance(m, dict):
                    continue
                m_scope = m.get("scope")
                if m_scope is not None and m_scope != scope:
                    break
                scoped_msgs.append(m)
            msgs = list(reversed(scoped_msgs))

        # Format for LLM prompt context: [{"role": ..., "content": ...}]
        llm_turns = []
        for m in msgs:
            if isinstance(m, dict) and m.get("role") in ("user", "assistant") and m.get("content"):
                llm_turns.append({"role": m["role"], "content": m["content"]})
        
        # Trim history if it exceeds max size (User + Assistant turns)
        max_turns = self.max_history_size * 2
        if len(llm_turns) > max_turns:
            llm_turns = llm_turns[-max_turns:]
        return llm_turns

    def get_last_assistant_turn(self, session_id: str) -> Optional[Dict[str, Any]]:
        """Returns the most recent assistant message from this session, if any."""
        curr = self.get_session(session_id)
        msgs = curr.get("messages", [])
        for m in reversed(msgs):
            if isinstance(m, dict) and m.get("role") == "assistant":
                return m
        return None

    def update_title(self, session_id: str, title: str) -> bool:
        curr = self.get_session(session_id)
        curr["title"] = title.strip()
        curr["updated_at"] = self._now_iso()
        self._sessions[session_id] = curr
        self._save_session_data(curr)
        return True

    def delete_session(self, session_id: str) -> bool:
        if session_id in self._sessions:
            del self._sessions[session_id]
        self._meta_cache = None
        path = self._get_file_path(session_id)
        if os.path.exists(path):
            try:
                os.remove(path)
                return True
            except Exception:
                return False
        return True

    def clear_all_sessions(self) -> int:
        self._sessions.clear()
        self._meta_cache = None
        count = 0
        if os.path.exists(self.storage_path):
            for fname in os.listdir(self.storage_path):
                if fname.endswith(".json"):
                    try:
                        os.remove(os.path.join(self.storage_path, fname))
                        count += 1
                    except Exception:
                        pass
        return count

    def reset_session(self, session_id: str):
        curr = self.get_session(session_id)
        curr["messages"] = []
        curr["updated_at"] = self._now_iso()
        self._sessions[session_id] = curr
        self._save_session_data(curr)

session_manager = SessionManager()
