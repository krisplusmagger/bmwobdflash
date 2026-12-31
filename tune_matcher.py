import os
import json
import zipfile
import tempfile
import re
import shutil
import logging
import zlib
from typing import List, Dict, Optional

logger = logging.getLogger('RFTX.TuneMatcher')


def _identifier(value):
    value = value.strip() if isinstance(value, str) else ""
    return "" if value.upper() in {"UNKNOWN", "N/A"} else value


class TuneMatcher:
    def __init__(self, tunes_directory: str = "."):
        """Initialize the TuneMatcher with the directory containing tune zip files."""
        self.tunes_directory = tunes_directory
        self.temp_dir = tempfile.mkdtemp()
        self.available_tunes = []
        self.extracted_paths = {}
        self._archive_versions = {}
        
    def scan_available_tunes(self) -> List[str]:
        """Scan the tunes directory for available zip files."""
        try:
            with os.scandir(self.tunes_directory) as entries:
                self.available_tunes = sorted(
                    e.name for e in entries if e.name.lower().endswith('.zip') and e.is_file()
                )
        except FileNotFoundError:
            self.available_tunes = []
        except OSError as exc:
            logger.warning("Cannot scan tunes directory: %s", exc)
            self.available_tunes = []
        logger.info(f"Found {len(self.available_tunes)} tune packages: {', '.join(self.available_tunes)}")
        return self.available_tunes
    
    def extract_tune_zip(self, zip_filename: str) -> str:
        """Extract a tune zip file to a temporary directory."""
        zip_path = os.path.join(self.tunes_directory, zip_filename)
        stat = os.stat(zip_path)
        version = (stat.st_ino, stat.st_mtime_ns, stat.st_size)
        if self._archive_versions.get(zip_filename) == version:
            return self.extracted_paths[zip_filename]

        # A package basename must never determine the extraction directory.
        with zipfile.ZipFile(zip_path, 'r') as zip_ref:
            extract_path = tempfile.mkdtemp(dir=self.temp_dir)
            try:
                zip_ref.extractall(extract_path)
            except Exception:
                shutil.rmtree(extract_path, ignore_errors=True)
                raise

        if zip_filename in self.extracted_paths:
            shutil.rmtree(self.extracted_paths[zip_filename], ignore_errors=True)
        self._archive_versions[zip_filename] = version
        self.extracted_paths[zip_filename] = extract_path
        return extract_path
    
    def find_tune_info_json(self, extract_path: str) -> Optional[Dict]:
        """Look for tune_info.json in the extracted directory."""
        json_path = os.path.join(extract_path, 'tune_info.json')
        if os.path.exists(json_path):
            try:
                with open(json_path, encoding="utf-8-sig") as f:
                    tune_info = json.load(f)
                if not isinstance(tune_info, dict) or not isinstance(tune_info.get('tunes'), list):
                    raise ValueError("expected an object with a tunes array")
                return tune_info
            except (OSError, ValueError, RecursionError) as exc:
                logger.warning("Cannot read tune_info.json: %s", exc)
        return None
    
    def find_matching_tunes(self, vin: str, ecu_id: str, sw_version: str) -> List[Dict]:
        """Find tunes that match the car's ECU information."""
        matching_tunes = []
        
        vin, ecu_id, sw_version = map(_identifier, (vin, ecu_id, sw_version))

        # Extract ECU type and engine code
        ecu_type = self._extract_ecu_type(ecu_id)
        engine_code = self._extract_engine_code(ecu_id, sw_version)
        
        logger.info(f"Searching for tunes matching ECU type: {ecu_type}, Engine: {engine_code}")
        
        # Scan all available tune zip files
        for zip_file in self.scan_available_tunes():
            try:
                extract_path = self.extract_tune_zip(zip_file)
            except (OSError, ValueError, zipfile.BadZipFile, RuntimeError, EOFError, zlib.error) as exc:
                logger.warning("Skipping invalid package %s: %s", zip_file, exc)
                continue

            tune_info = self.find_tune_info_json(extract_path)
            if tune_info is None and os.path.exists(os.path.join(extract_path, 'tune_info.json')):
                # Malformed compatibility metadata must not fall back to filename guesses.
                continue

            # Walk through the extracted directory to find .bin files
            for root, dirs, files in os.walk(extract_path):
                for file in files:
                    if file.lower().endswith('.bin'):
                        # Determine tune type from folder structure and filename
                        relative_path = os.path.relpath(root, extract_path)
                        tune_type = self._determine_tune_type(relative_path, file)
                        
                        # Check if this tune matches the ECU
                        match_confidence = self._check_tune_match(
                            file, relative_path, tune_info, 
                            vin, ecu_id, sw_version, ecu_type, engine_code
                        )
                        
                        if match_confidence > 0:
                            matching_tunes.append({
                                'zip_file': zip_file,
                                'bin_file': file,
                                'relative_path': relative_path,
                                'full_path': os.path.join(root, file),
                                'tune_type': tune_type,
                                'match_confidence': match_confidence,
                                'ecu_type': ecu_type,
                                'engine_code': engine_code
                            })
        
        # Sort by match confidence (higher is better)
        matching_tunes.sort(key=lambda x: (-x['match_confidence'], x['zip_file'],
                                           x['relative_path'], x['bin_file']))
        logger.info(f"Found {len(matching_tunes)} matching tunes")
        return matching_tunes
    
    def _extract_ecu_type(self, ecu_id: str) -> str:
        """Extract the ECU type from the ECU ID."""
        # Common BMW ECU types
        ecu_patterns = [
            r'MSD8[0-9]',    # MSD80, MSD81, etc.
            r'MEVD17\.[0-9]', # MEVD17.x
            r'MG1',          # MG1
            r'MD1',          # MD1
            r'MSV[0-9]+',    # MSV70, MSV80, etc.
            r'DME[0-9]*'     # DME, DME7, etc.
        ]
        
        for pattern in ecu_patterns:
            match = re.search(pattern, ecu_id, re.IGNORECASE)
            if match:
                return match.group(0).upper()
        
        return "UNKNOWN"
    
    def _extract_engine_code(self, ecu_id: str, sw_version: str) -> str:
        """Extract the engine code from ECU ID or software version."""
        # Common BMW engine codes
        engine_patterns = [
            r'N54',
            r'N55',
            r'S55',
            r'B58',
            r'S58',
            r'N52',
            r'N20',
            r'B48'
        ]
        
        # Check in both ECU ID and software version
        combined = ecu_id + " " + sw_version
        
        for pattern in engine_patterns:
            if re.search(pattern, combined, re.IGNORECASE):
                return pattern.upper()
        
        return "UNKNOWN"
    
    def _determine_tune_type(self, relative_path: str, filename: str) -> str:
        """Determine the tune type from the path and filename."""
        # Check for common tune type indicators in the path
        path_lower = relative_path.lower()
        file_lower = filename.lower()
        combined = path_lower + " " + file_lower
        
        # Look for stage information
        stage_match = re.search(r'stage\s*(\d+)', combined)
        stage = f"Stage {stage_match.group(1)}" if stage_match else ""
        
        # Look for fuel type
        fuel_type = ""
        if "e85" in combined:
            fuel_type = "E85"
        elif "e50" in combined:
            fuel_type = "E50"
        elif "e30" in combined:
            fuel_type = "E30"
        elif "pump" in combined or "91" in combined or "93" in combined:
            octane_match = re.search(r'(\d{2,3})oct', combined)
            if octane_match:
                fuel_type = f"{octane_match.group(1)} Octane"
            else:
                fuel_type = "Pump Gas"
            
        # Look for turbo configuration
        turbo_config = ""
        if "single turbo" in combined or "single_turbo" in combined:
            turbo_config = "Single Turbo"
        elif "hybrid turbo" in combined or "hybrid_turbo" in combined:
            turbo_config = "Hybrid Turbo"
        elif "stock turbo" in combined or "stock_turbo" in combined:
            turbo_config = "Stock Turbo"
            
        # Look for special features
        features = []
        if "burble" in combined:
            features.append("Burble")
        if "pops" in combined:
            features.append("Pops & Bangs")
        if "meth" in combined or "methanol" in combined:
            features.append("Methanol")
        if "race" in combined:
            features.append("Race")
        if "track" in combined:
            features.append("Track")
        if "stock" in combined and "turbo" not in combined:
            features.append("Stock")
        
        # Combine the information
        tune_parts = [p for p in [stage, fuel_type, turbo_config] if p]
        if features:
            tune_parts.append("(" + ", ".join(features) + ")")
            
        if tune_parts:
            return " ".join(tune_parts)
        
        # If we couldn't determine a specific type, use the filename without extension
        return os.path.splitext(filename)[0]
    
    def _check_tune_match(self, filename: str, relative_path: str, 
                         tune_info: Optional[Dict], vin: str, 
                         ecu_id: str, sw_version: str,
                         ecu_type: str, engine_code: str) -> int:
        """
        Check if a tune matches the car's ECU.
        Returns a confidence score (0-100) where higher is better match.
        """
        if tune_info is not None:
            # Only definitions that apply to this binary may contribute a score.
            scores = (
                self._score_definition(tune, filename, relative_path, vin, ecu_id,
                                       sw_version, ecu_type, engine_code)
                for tune in tune_info['tunes'] if isinstance(tune, dict)
            )
            return max(scores, default=0)

        path = (relative_path + '/' + os.path.splitext(filename)[0]).casefold()
        candidates = [(ecu_id, 90), (sw_version, 85), (ecu_type, 80), (engine_code, 75)]
        return max((score for value, score in candidates
                    if _identifier(value) and value.casefold() in path), default=0)

    @staticmethod
    def _score_definition(tune, filename, relative_path, vin, ecu_id,
                          sw_version, ecu_type, engine_code):
        folder = relative_path.replace(os.sep, '/')
        member = filename if folder == '.' else f"{folder}/{filename}"
        for field, values in [('bin_files', (filename, member)), ('paths', (folder,))]:
            if field in tune:
                entries = tune[field]
                if not isinstance(entries, list) or not any(v in entries for v in values):
                    return 0

        # A conflicting requirement (e.g. software version) rules out this definition
        # even if another field, such as ECU type, would match.
        score = 0
        for field, value, weight in [('ecu_id', ecu_id, 100), ('sw_version', sw_version, 95),
                                     ('ecu_type', ecu_type, 85), ('engine_code', engine_code, 80)]:
            if field in tune:
                if not _identifier(value) or _identifier(tune[field]).casefold() != value.casefold():
                    return 0
                score = max(score, weight)

        if 'vin_pattern' in tune:
            pattern = tune['vin_pattern']
            if not _identifier(vin) or not _identifier(pattern):
                return 0
            try:
                if not re.search(pattern, vin):
                    return 0
            except (re.error, OverflowError, RecursionError):
                return 0
            score = max(score, 90)

        return score if 'bin_files' in tune or 'paths' in tune else max(0, score - 10)

    def cleanup(self):
        """Clean up temporary files."""
        try:
            shutil.rmtree(self.temp_dir)
            logger.info("Cleaned up temporary files")
        except Exception as e:
            logger.error(f"Error cleaning up temporary files: {str(e)}")
