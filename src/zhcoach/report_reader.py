"""Reading layout for the local feasibility document; source stays unchanged."""
import re


def feasibility_blocks(source):
    blocks=[];paragraph=[]
    def clean(text):return re.sub(r'`([^`]+)`',r'\1',text)
    def flush():
        if paragraph:blocks.append(('body',clean(' '.join(paragraph))));paragraph.clear()
    for line in source.splitlines():
        line=line.strip()
        if not line:flush();continue
        if line.startswith('|'):
            flush()
            if re.fullmatch(r'[| :\-]+',line):continue
            cells=[clean(c.strip()) for c in line.strip('|').split('|')]
            if cells[0]=='Area':continue
            if len(cells)==3:
                blocks.extend([('h3',cells[0]),('body','Verified source and functions: '+cells[1]),
                               ('body','Integration consequence: '+cells[2])])
            else:blocks.append(('body',clean(line)))
        elif line.startswith('# '):flush();blocks.append(('h1',clean(line[2:])))
        elif line.startswith('## '):flush();blocks.append(('h2',clean(line[3:])))
        elif line.startswith('- '):flush();blocks.append(('body','• '+clean(line[2:])))
        else:paragraph.append(line)
    flush()
    return blocks
