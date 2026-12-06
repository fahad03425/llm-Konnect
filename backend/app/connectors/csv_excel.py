
import pandas as pd
import chardet
import csv
import io
import os
from typing import Optional, List, Dict, Any
from app.connectors.base import Connector


# Detect CSV encoding, delimiter, and the actual header row.
def _sniff_csv_format(file_path: str) -> tuple[str, str, int]:
    """Detects encoding, delimiter, and the likely header row."""
    # Read binary data to identify the file's character encoding.
    with open(file_path, 'rb') as f:
        raw_data = f.read(10000)
    result = chardet.detect(raw_data)
    encoding = result['encoding'] or 'utf-8'

    # Read file lines to detect the delimiter and header position.
    with open(file_path, 'r', encoding=encoding, errors='replace') as f:
        lines = f.readlines()
        
    if not lines:
        return encoding, ',', 0
        
    # Detect the delimiter from a sample of the CSV content.
    # This also helps handle files with different separator formats.
    sniffer = csv.Sniffer()
    sample = "".join(lines[:min(20, len(lines))])
    
    try:
        dialect = sniffer.sniff(sample)
        delimiter = dialect.delimiter
    except csv.Error:
        delimiter = ','
        
    header_idx = 0
    max_cols = 0
    
    # Use csv.reader to correctly handle quoted values containing commas.
    reader = csv.reader(lines[:20], delimiter=delimiter, skipinitialspace=True)
    for i, cols in enumerate(reader):
        if not cols:
            continue
        cols = [c.strip() for c in cols]
        # Identify the row with the highest number of non-empty columns.
        non_empty = len([c for c in cols if c])
        if non_empty > max_cols:
            max_cols = non_empty
            header_idx = i
            
    return encoding, delimiter, header_idx


# Handles reading and previewing CSV files.
class CSVConnector(Connector):
    def __init__(self, file_path: str):
        self.file_path = file_path
        # Store detected CSV settings for use during data loading.
        self.encoding, self.delimiter, self.header_idx = _sniff_csv_format(file_path)

    def fetch(self, **kwargs) -> pd.DataFrame:
        # Read the complete CSV file using the detected format.
        df = pd.read_csv(
            self.file_path, 
            encoding=self.encoding, 
            sep=self.delimiter, 
            skiprows=self.header_idx,
            skip_blank_lines=True,
            skipinitialspace=True,
            on_bad_lines='skip' # ragged rows handling
        )
        # Identify the connector used to load the source data.
        df['source_connector'] = "csv"
        # Keep track of the approximate original row number in the file.
        df['source_row'] = df.index + self.header_idx + 2 
        return df

    def preview(self, n: int = 5, **kwargs) -> pd.DataFrame:
        # Load a limited number of rows to preview the CSV data.
        df = pd.read_csv(
            self.file_path, 
            encoding=self.encoding, 
            sep=self.delimiter, 
            skiprows=self.header_idx,
            skip_blank_lines=True,
            skipinitialspace=True,
            on_bad_lines='skip',
            nrows=n
        )
        # Add source information to the preview for data traceability.
        df['source_connector'] = "csv"
        df['source_row'] = df.index + self.header_idx + 2
        return df

    def describe(self) -> str:
        # Provide a readable description of the connected CSV file.
        return f"CSV/Text Connector reading from {os.path.basename(self.file_path)}"


# Find the actual header row in an Excel sheet, ignoring title or branding rows.
def _find_excel_header(df: pd.DataFrame) -> int:
    """Heuristic to find the true header row in an Excel sheet to skip branding."""
    # Check the first 20 rows and identify the row with the most non-empty string values.
    max_non_null = 0
    header_idx = 0
    for i in range(min(20, len(df))):
        row = df.iloc[i]
        non_null_strings = row.apply(lambda x: isinstance(x, str) and str(x).strip() != "").sum()
        if non_null_strings > max_non_null:
            max_non_null = non_null_strings
            header_idx = i
    return header_idx


# Handles reading and previewing Excel workbook data.
class ExcelConnector(Connector):
    def __init__(self, file_path: str):
        self.file_path = file_path

    def _read_sheet(self, sheet_name: Optional[str] = None, nrows: Optional[int] = None) -> pd.DataFrame:
        # Read the initial rows without headers to detect the actual header position.
        preview_df = pd.read_excel(self.file_path, sheet_name=sheet_name or 0, nrows=30, header=None)
        if preview_df.empty:
            return pd.DataFrame()
            
        # Find the row containing the actual column names.
        header_idx = _find_excel_header(preview_df)
        
        # Read the selected sheet using the detected header row.
        df = pd.read_excel(self.file_path, sheet_name=sheet_name or 0, skiprows=header_idx, nrows=nrows)
        # Remove columns that contain no data.
        df = df.dropna(axis=1, how='all')
        
        # Add connector and original row information for source tracking.
        df['source_connector'] = "excel"
        df['source_row'] = df.index + header_idx + 2
        return df

    def fetch(self, sheet_name: Optional[str] = None, **kwargs) -> pd.DataFrame:
        # Fetch all records from the requested Excel sheet.
        return self._read_sheet(sheet_name=sheet_name)

    def preview(self, n: int = 5, sheet_name: Optional[str] = None, **kwargs) -> pd.DataFrame:
        # Return a limited preview of the requested Excel sheet.
        return self._read_sheet(sheet_name=sheet_name, nrows=n)

    def list_sheets(self) -> List[str]:
        # Get the names of all available sheets in the Excel workbook.
        xls = pd.ExcelFile(self.file_path)
        return xls.sheet_names

    def capabilities(self) -> Dict[str, Any]:
        # Indicate that this connector supports multiple Excel sheets.
        return {"multi_sheet": True}

    def describe(self) -> str:
        # Provide a readable description of the connected Excel file.
        return f"Excel Connector reading from {os.path.basename(self.file_path)}"
