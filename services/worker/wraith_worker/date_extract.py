"""Publication-date extraction helpers used by the scraper engine.

Ported from the legacy article loader; no network or storage dependencies.
"""

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Optional

from bs4 import BeautifulSoup


def _extract_from_jsonld(soup: BeautifulSoup) -> Optional[datetime]:
    """Extract date from JSON-LD structured data."""
    for script in soup.find_all('script', type='application/ld+json'):
        if not script.string:
            continue
        try:
            data = json.loads(script.string)
            # Handle both single objects and arrays
            if isinstance(data, list):
                for item in data:
                    date = _parse_jsonld_date(item)
                    if date:
                        return date
            else:
                date = _parse_jsonld_date(data)
                if date:
                    return date
        except (json.JSONDecodeError, TypeError):
            continue
    return None


def _parse_jsonld_date(data: dict) -> Optional[datetime]:
    """Parse date from a JSON-LD object."""
    # Look for datePublished in BlogPosting, NewsArticle, Article
    date_fields = ['datePublished', 'dateCreated', 'datePosted']
    for field in date_fields:
        if field in data:
            return _parse_date_string(data[field])
    return None


def _extract_from_meta(soup: BeautifulSoup) -> Optional[datetime]:
    """Extract date from meta tags."""
    meta_properties = [
        'article:published_time',
        'og:article:published_time',
        'og:published_time',
        'date',
        'pubdate',
        'publish_date',
        'DC.date.issued',
    ]
    
    for prop in meta_properties:
        # Check property attribute
        meta = soup.find('meta', property=prop)
        if meta and meta.get('content'):
            date = _parse_date_string(meta['content'])
            if date:
                return date
        
        # Check name attribute
        meta = soup.find('meta', attrs={'name': prop})
        if meta and meta.get('content'):
            date = _parse_date_string(meta['content'])
            if date:
                return date
    
    return None


def _extract_from_time_element(soup: BeautifulSoup) -> Optional[datetime]:
    """Extract date from <time> elements."""
    for time_elem in soup.find_all('time'):
        datetime_attr = time_elem.get('datetime')
        if datetime_attr:
            date = _parse_date_string(datetime_attr)
            if date:
                return date
    return None


def _extract_from_geplaatst_op(soup: BeautifulSoup) -> Optional[datetime]:
    """Extract date from 'Geplaatst op:' pattern (Frank Energie style).
    
    Looks for patterns like: <p>Geplaatst op: <b>21 oktober 2025</b></p>
    """
    # Find any element containing "Geplaatst op"
    for elem in soup.find_all(string=re.compile(r'Geplaatst op', re.IGNORECASE)):
        # Get the parent element
        parent = elem.parent
        if parent:
            # Look for a <b> tag with the date
            bold = parent.find('b')
            if bold:
                date_text = bold.get_text(strip=True)
                date = _parse_dutch_date(date_text)
                if date:
                    return date
            # Also try the full text content
            full_text = parent.get_text()
            date = _parse_dutch_date(full_text)
            if date:
                return date
    return None


# Dutch month names to month numbers (full names)
DUTCH_MONTHS = {
    'januari': 1, 'februari': 2, 'maart': 3, 'april': 4,
    'mei': 5, 'juni': 6, 'juli': 7, 'augustus': 8,
    'september': 9, 'oktober': 10, 'november': 11, 'december': 12
}

# Dutch abbreviated month names (e.g., "21 Okt. 2025")
DUTCH_MONTHS_ABBREV = {
    'jan': 1, 'feb': 2, 'mrt': 3, 'apr': 4,
    'mei': 5, 'jun': 6, 'jul': 7, 'aug': 8,
    'sep': 9, 'okt': 10, 'nov': 11, 'dec': 12
}

# Combined months for pattern matching
ALL_DUTCH_MONTHS = {**DUTCH_MONTHS, **DUTCH_MONTHS_ABBREV}

# Pattern for Dutch dates like "1 juni 2022", "23 december 2024", or "21 Okt. 2025"
DUTCH_DATE_PATTERN = re.compile(
    r'\b(\d{1,2})\s+(' + '|'.join(ALL_DUTCH_MONTHS.keys()) + r')\.?\s+(\d{4})\b',
    re.IGNORECASE
)


def _parse_dutch_date(text: str) -> Optional[datetime]:
    """Parse a Dutch date string into a datetime object.
    
    Args:
        text: Text that may contain a Dutch date like "21 oktober 2025"
        
    Returns:
        datetime if found and valid, None otherwise
    """
    matches = DUTCH_DATE_PATTERN.findall(text)
    if not matches:
        return None
    
    day, month_name, year = matches[0]
    month = ALL_DUTCH_MONTHS.get(month_name.lower())
    
    if month:
        try:
            dt = datetime(int(year), month, int(day), tzinfo=timezone.utc)
            return dt
        except ValueError:
            pass
    
    return None


def _extract_from_dutch_text(soup: BeautifulSoup) -> Optional[datetime]:
    """Extract date from Dutch date text in page content.
    
    Looks for patterns like "1 juni 2022", "23 december 2024".
    """
    # Get text content from main content areas
    # Try common article content containers first
    content_selectors = [
        'article',
        'main',
        '.content',
        '.article-content',
        '.post-content',
        '[role="main"]',
    ]
    
    text_content = ""
    for selector in content_selectors:
        elements = soup.select(selector)
        if elements:
            text_content = " ".join(elem.get_text() for elem in elements)
            break
    
    # Fallback to body if no specific content area found
    if not text_content:
        body = soup.find('body')
        if body:
            text_content = body.get_text()
    
    if not text_content:
        return None
    
    # Find Dutch date patterns
    matches = DUTCH_DATE_PATTERN.findall(text_content)
    if not matches:
        return None
    
    # Use the first match (usually the publication date at the top)
    day, month_name, year = matches[0]
    month = ALL_DUTCH_MONTHS.get(month_name.lower())
    
    if month:
        try:
            dt = datetime(int(year), month, int(day), tzinfo=timezone.utc)
            return dt
        except ValueError:
            pass
    
    return None


def _parse_date_string(date_str: str) -> Optional[datetime]:
    """Parse various date string formats into datetime."""
    if not date_str:
        return None
    
    # Common date formats
    formats = [
        '%Y-%m-%d',
        '%Y-%m-%dT%H:%M:%S',
        '%Y-%m-%dT%H:%M:%SZ',
        '%Y-%m-%dT%H:%M:%S%z',
        '%Y-%m-%dT%H:%M:%S.%f%z',
        '%Y-%m-%dT%H:%M:%S.%fZ',
        '%d-%m-%Y',
        '%d/%m/%Y',
        '%Y/%m/%d',
    ]
    
    for fmt in formats:
        try:
            dt = datetime.strptime(date_str.strip(), fmt)
            # Add UTC timezone if not present
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except ValueError:
            continue
    
    # Try ISO format as fallback
    try:
        # Handle various ISO format variations
        clean_str = date_str.replace('Z', '+00:00')
        dt = datetime.fromisoformat(clean_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        pass
    
    return None
