
import pandas as pd
import json
import os
from typing import Optional
from app.connectors.base import Connector


# Connector for loading and previewing JSON and JSONL files.
class JSONConnector(Connector):
    def __init__(self, file_path: str):
        # Store the path of the input JSON file.
        self.file_path = file_path

    def _find_records_array(self, data: any) -> list:
        """Finds the main array of records in potentially wrapped JSON."""
        # If JSON data is already a list, use it directly as records.
        if isinstance(data, list):
            return data
        elif isinstance(data, dict):
            # Find the largest array inside a dictionary.
            # This supports JSON files where records are stored inside a wrapper object.
            largest_array = []
            for val in data.values():
                if isinstance(val, list) and len(val) > len(largest_array):
                    largest_array = val
            return largest_array
        # Return an empty list if no records array is found.
        return []

    def _load_data(self) -> pd.DataFrame:
        # Handle JSON Lines files where each line contains a separate JSON record.
        if self.file_path.endswith('.jsonl'):
            df = pd.read_json(self.file_path, lines=True)
            return df
            
        # Load standard JSON data from the file.
        with open(self.file_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
            
        # Extract the main records array from the loaded JSON structure.
        records = self._find_records_array(data)
        if not records:
            return pd.DataFrame()
            
        # Flatten nested JSON objects into columns for easier analysis.
        # Example: product.generic_name becomes product_generic_name.
        df = pd.json_normalize(records, sep='_')
        return df

    def fetch(self, **kwargs) -> pd.DataFrame:
        # Load all available records from the JSON file.
        df = self._load_data()
        if not df.empty:
            # Add source information to support data traceability.
            df['source_connector'] = "json"
            # Record the original row position of each loaded record.
            df['source_row'] = df.index + 1
        return df

    def preview(self, n: int = 5, **kwargs) -> pd.DataFrame:
        # Load JSON data and return only the requested number of records.
        df = self._load_data()
        if not df.empty:
            df = df.head(n).copy()
            # Include source information in the preview results.
            df['source_connector'] = "json"
            df['source_row'] = df.index + 1
        return df

    def describe(self) -> str:
        # Return a readable description of the connected JSON file.
        return f"JSON Connector reading from {os.path.basename(self.file_path)}"
