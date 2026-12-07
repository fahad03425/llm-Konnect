import io
import json
import os
from typing import Optional
import pandas as pd
from app.connectors.base import Connector
from app.security.crypto import decrypt_file_to_bytes, is_encrypted_file


class JSONConnector(Connector):
    def __init__(self, file_path: str):
        self.file_path = file_path

    def _find_records_array(self, data: any) -> list:
        """Finds the main array of records in potentially wrapped JSON."""
        if isinstance(data, list):
            return data
        elif isinstance(data, dict):
            # Heuristic: find the largest array in the dict
            largest_array = []
            for val in data.values():
                if isinstance(val, list) and len(val) > len(largest_array):
                    largest_array = val
            return largest_array
        return []

    def _load_data(self) -> pd.DataFrame:
        raw_bytes = decrypt_file_to_bytes(self.file_path)
        text = raw_bytes.decode("utf-8", errors="replace")
        if self.file_path.lower().endswith(".jsonl"):
            df = pd.read_json(io.StringIO(text), lines=True)
            return df

        data = json.loads(text)
        records = self._find_records_array(data)
        if not records:
            if isinstance(data, dict) and data:
                return pd.json_normalize([data], sep="_")
            return pd.DataFrame()

        # Flatten nested JSON objects (e.g., product.generic_name -> product_generic_name)
        df = pd.json_normalize(records, sep="_")
        return df

    def fetch(self, **kwargs) -> pd.DataFrame:
        df = self._load_data()
        if not df.empty:
            df["source_connector"] = "json"
            df["source_row"] = df.index + 1
        return df

    def preview(self, n: int = 5, **kwargs) -> pd.DataFrame:
        df = self._load_data()
        if not df.empty:
            df = df.head(n).copy()
            df["source_connector"] = "json"
            df["source_row"] = df.index + 1
        return df

    def describe(self) -> str:
        enc_badge = " (Encrypted At Rest)" if is_encrypted_file(self.file_path) else ""
        return f"JSON Connector reading from {os.path.basename(self.file_path)}{enc_badge}"
