"""Managed Markdown only; text and link destinations escaped independently."""
import html
import re
from datetime import UTC,datetime
from urllib.parse import quote
from .contracts import ATS,text,web_url
from ..operations.gitstore import OpsError

START='<!-- INTERNSHIP_TABLE_START -->'
END='<!-- INTERNSHIP_TABLE_END -->'
VERSION='readme-1'
COLUMNS='| Company | Role | Location | ATS | Resume | Apply | Age |'

def escape(value):
    text(value);value=' '.join(value.split());result=[]
    for c in value:
        if c in '&<>':result.append(html.escape(c))
        elif c in '|[]()`\\*_!#@{}':result.append('&#'+str(ord(c))+';')
        else:result.append(c)
    return ''.join(result)

def link(label,url):return '['+label+']('+quote(web_url(url),safe=':/?&=%+;,@~.-_')+')'
def age(seconds):
    if seconds<0:raise OpsError('future_publication')
    minutes=int(seconds//60)
    return '&lt;1m' if minutes<1 else str(minutes)+'m' if minutes<60 else str(minutes//60)+'h'+(' '+str(minutes%60)+'m' if minutes%60 else '')
def stamp(value):return datetime.fromtimestamp(value,UTC).strftime('%Y-%m-%d %H:%M UTC') if value is not None else 'Not yet verified'
def section(rows,*,target_term,as_of,source_checked,published,health,environment):
    lines=['## '+escape(target_term)+' Internships','', 'Fresh internship opportunities with corresponding private resume links.','']
    if environment=='synthetic':lines+=['**SYNTHETIC PREVIEW — fictional opportunities; links are not live.**','']
    lines+=['Last successful source check: '+stamp(source_checked),'', 'Last successful publication: '+stamp(published),'','Age as of: '+stamp(as_of)+' | Active opportunities: '+str(len(rows)), '', 'Status: '+{'healthy':'Source verified','degraded':'Source check unavailable; showing nonexpired last-known results','not_checked':'Source not yet checked'}[health], '']
    lines+=[COLUMNS,'| --- | --- | --- | --- | --- | --- | --- |']
    for p in sorted(rows,key=lambda v:(-v['source_posted_at'],v['listing_id'])):
        lines+=['| '+' | '.join([escape(p['company']),escape(p['role']),'<br>'.join(escape(v) for v in p['locations']),ATS[p['ats']],link('PDF',p['private_url']),link('Apply',p['application_url']),age(as_of-p['source_posted_at'])])+' |']
    if not rows:lines+=['','No currently verified opportunities within the configured freshness window.']
    lines+=['','Resume links require authorized access to the separate private resume repository.','Posting age uses the source-reported timestamp, which may differ from employer publication time.','Discovery data: [SimplifyJobs](https://github.com/SimplifyJobs/Summer2027-Internships); no affiliation implied.']
    return '\n'.join(lines)+'\n'
def replace(document,generated):
    if not isinstance(document,str) or len(document.encode())>2000000 or document.count(START)!=1 or document.count(END)!=1 or document.index(START)>document.index(END):raise OpsError('readme_markers_invalid')
    if START in generated or END in generated:raise OpsError('generated_marker_injection')
    return document[:document.index(START)+len(START)]+'\n'+generated+document[document.index(END):]
def validate(document):
    generated=document.split(START)[1].split(END)[0] if document.count(START)==document.count(END)==1 else ''
    if document.find(START)>document.find(END) or generated.count(COLUMNS)!=1 or any(line.startswith('| ') and line.count('|')!=8 for line in generated.splitlines()):raise OpsError('generated_readme_invalid')
    if any(v in generated for v in ['{{','{%','<script','![','javascript:']):raise OpsError('generated_readme_invalid')
    return True
