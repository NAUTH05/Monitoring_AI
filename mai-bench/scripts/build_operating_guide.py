"""Create a versioned guide from README, preserving reference styles/page setup."""
import argparse
from copy import deepcopy
from pathlib import Path
import re

from docx import Document
from docx.shared import Pt
from docx.oxml import OxmlElement
from docx.oxml.ns import qn


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--reference',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    a=p.parse_args()
    if a.output.exists():raise FileExistsError('Choose a new versioned output')
    doc=Document(a.reference)
    paragraph_styles={s.style_id:s for s in doc.styles if s.type==1}
    table_style=doc.tables[0].style if doc.tables else None
    heading=paragraph_styles['Heading1']
    numbering=doc.part.numbering_part.element
    def list_id(kind):
        abstract_id=max([int(x.get(qn('w:abstractNumId'))) for x in numbering.findall(qn('w:abstractNum'))]+[-1])+1
        abstract=OxmlElement('w:abstractNum');abstract.set(qn('w:abstractNumId'),str(abstract_id))
        level=OxmlElement('w:lvl');level.set(qn('w:ilvl'),'0')
        for tag,value in [('start','1'),('numFmt',kind),('lvlText','%1.' if kind=='decimal' else '•')]:
            child=OxmlElement('w:'+tag);child.set(qn('w:val'),value);level.append(child)
        props=OxmlElement('w:pPr');indent=OxmlElement('w:ind');indent.set(qn('w:left'),'360');indent.set(qn('w:hanging'),'360');props.append(indent);level.append(props)
        abstract.append(level);numbering.append(abstract)
        num_id=max([int(x.get(qn('w:numId'))) for x in numbering.findall(qn('w:num'))]+[0])+1
        num=OxmlElement('w:num');num.set(qn('w:numId'),str(num_id))
        ref=OxmlElement('w:abstractNumId');ref.set(qn('w:val'),str(abstract_id));num.append(ref);numbering.append(num)
        return num_id
    numbers,bullets=list_id('decimal'),list_id('bullet')
    body=doc.element.body
    for element in list(body):
        if element.tag!=qn('w:sectPr'):body.remove(element)
    code=False; table=None
    source=Path(__file__).resolve().parents[1]/'README.md'
    lines=[];pending=[];in_code=False
    def flush():
        if pending:lines.append(' '.join(pending));pending.clear()
    for raw in source.read_text(encoding='utf-8').splitlines():
        if raw.startswith('```'):
            flush();lines.append(raw);in_code=not in_code
        elif in_code:lines.append(raw)
        elif not raw.strip():flush();lines.append('')
        elif raw.startswith(('#','|','- ')) or re.match(r'\d+\. ',raw):
            flush()
            if raw.startswith(('#','|')):lines.append(raw)
            else:pending.append(raw)
        else:pending.append(raw)
    flush()
    for line in lines:
        if line.startswith('```'):
            code=not code;table=None;continue
        if code:
            paragraph=doc.add_paragraph()
            paragraph.paragraph_format.space_after=Pt(0)
            paragraph.paragraph_format.line_spacing=1
            run=paragraph.add_run(line or ' ');run.font.name='Courier New';run.font.size=Pt(8)
            continue
        if not line.strip():table=None;continue
        if line.startswith('|'):
            parts=[v.strip() for v in line.strip('|').split('|')]
            if all(re.fullmatch('[-:]+',x) for x in parts):continue
            if table is None:
                table=doc.add_table(rows=1,cols=len(parts))
                if table_style is not None:table.style=table_style
                cells=table.rows[0].cells
                props=table.rows[0]._tr.get_or_add_trPr();props.append(OxmlElement('w:tblHeader'))
            else:cells=table.add_row().cells
            for cell,value in zip(cells,parts):
                cell.text=value.replace('`','')
                for paragraph in cell.paragraphs:
                    for run in paragraph.runs:run.font.size=Pt(10)
            continue
        if line.startswith('# '):
            doc.add_paragraph('MAI-BENCH 0.2 — Operating guide',style='Title')
            doc.add_paragraph('Versioned revision: 3 December 2026. Supported dev baseline: ade038b8da08120b9fc82232a5dec7114429bab8.')
            doc.add_paragraph('Hướng dẫn vận hành và kiểm chứng. Original guide and manuscripts are preserved; incomplete measurements remain NOT MEASURED.')
        elif line.startswith('## '):
            para=doc.add_paragraph(line[3:],style=heading);para.paragraph_format.keep_with_next=True
        else:
            numbered=bool(re.match(r'\d+\. ',line));listed=line.startswith('- ')
            style='ListParagraph' if listed or numbered else 'Normal'
            text=re.sub(r'^\d+\. ','',line) if numbered else line[2:] if listed else line
            paragraph=doc.add_paragraph(style=paragraph_styles[style])
            paragraph.paragraph_format.keep_together=True
            text=re.sub(r',(?=\S)',', ',text)
            if listed or numbered:
                props=paragraph._p.get_or_add_pPr();numpr=OxmlElement('w:numPr')
                for tag,value in [('ilvl',0),('numId',numbers if numbered else bullets)]:
                    element=OxmlElement('w:'+tag);element.set(qn('w:val'),str(value));numpr.append(element)
                props.append(numpr)
            for part in re.split(r'(\*\*.*?\*\*)',text):
                run=paragraph.add_run(part.strip('*').replace('`',''));run.bold=part.startswith('**')
    a.output.parent.mkdir(parents=True,exist_ok=True)
    doc.core_properties.title='MAI-BENCH 0.2 operating guide'
    doc.core_properties.subject='Versioned compatibility, reproducibility and empirical measurement workflow'
    doc.save(a.output)
    print(a.output)


if __name__=='__main__':main()
