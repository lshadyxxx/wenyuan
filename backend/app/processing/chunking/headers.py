"""Markdown table header state ported from the locked source header_tracker.go."""
import re

START = re.compile(r'^\s*(?:\|[^|\n]*)+[\r\n]+\s*(?:\|\s*:?-{3,}:?\s*)+\|?[\r\n]+$',re.S|re.I|re.ASCII)
ROW = re.compile(r'^\s*(?:\|[^|\n]*)+\|\s*$',re.M|re.ASCII)
END = re.compile(r'^\s*$|^\s*[^|\s].*$',re.S|re.I|re.ASCII)


def column_row(header):
    return next((line.strip() for line in header.split('\n')
        if line.strip() and '---' not in line and line.strip('| \t')), '')


def columns(line):
    line=line.strip()
    if not line.startswith('|'):return 0
    parts=re.split(r'(?<!\\)\|',line) if '\\' not in line else cells(line)
    if parts and not parts[0].strip():parts=parts[1:]
    if parts and not parts[-1].strip():parts=parts[:-1]
    return len(parts)


def cells(line):
    parts=[];start=slashes=0
    for i,char in enumerate(line):
        if char=='\\':slashes+=1;continue
        if char=='|' and slashes%2==0:parts.append(line[start:i]);start=i+1
        slashes=0
    return parts+[line[start:]]


def row_columns(text):
    return next((columns(line) for line in text.split('\n') if line.strip() and ROW.search(line.strip())),0)


def mismatch(header,unit):
    a,b=columns(column_row(header)),row_columns(unit)
    return a>0 and b>0 and a!=b


class HeaderTracker:
    def __init__(self):
        self.header=''
        self.pending_extend=self.pending_break=self.ended=False
        self.boundary=False

    def clear(self):
        self.header='';self.pending_extend=False;self.ended=True

    def update(self,unit):
        self.boundary=False
        if self.pending_break:
            self.pending_break=False
            if self.header:
                self.clear();self.boundary=row_columns(unit)>0
        if self.header and END.search(unit):self.clear()
        if self.header and not self.pending_extend:
            if unit.rstrip(' \t\r').endswith(('\n\n','\r\n\r\n')):self.pending_break=True
            elif mismatch(self.header,unit):self.clear();self.boundary=True
        if self.pending_extend:
            if self.header and ROW.search(unit):
                separator=next((line+'\n' for line in self.header.split('\n') if '---' in line),'')
                self.header=unit+separator
            self.pending_extend=False
        if not self.header and not self.ended and START.search(unit):
            self.header=unit
            self.pending_extend=not unit.split('\n')[0].strip('| \t\r')
        if not self.header:self.ended=False
