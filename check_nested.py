"""Conservative post-hoc warning when the outer process masked a pytest failure."""
import re


def nested_failure(tag, text):
    if tag!='zero_exit' or not isinstance(text,str):
        return False
    return bool(re.search(r'^FAILED\s+\S+::',text,re.M) and re.search(r'\b[1-9][0-9]* failed\b',text))
