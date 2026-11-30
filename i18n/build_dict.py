import json,glob,sys
seen={}
for f in sorted(glob.glob('/home/claude/i18n/d*.txt')):
    for ln,line in enumerate(open(f,encoding='utf-8'),1):
        line=line.rstrip('\n')
        if not line.strip():continue
        parts=line.split(' ¦ ')
        if len(parts)!=4:
            parts=[p.strip() for p in line.split('¦')]
            if len(parts)!=4: sys.exit(f'{f}:{ln}: {len(parts)} Spalten: {line[:80]}')
        parts=[p.strip() for p in parts]
        k=parts[0]
        if k in seen and seen[k]!=parts[1:]: print('Doppelt (überschrieben):',k)
        seen[k]=parts[1:]
rows=[[k]+v for k,v in seen.items()]
PAT=json.load(open('/home/claude/i18n/pat.json',encoding='utf-8'))
js='const I18N_TR='+json.dumps(rows,ensure_ascii=False,separators=(',',':'))+';const I18N_PAT='+json.dumps(PAT,ensure_ascii=False,separators=(',',':'))+';'
p='/home/claude/alpen-schneekarte.html';s=open(p,encoding='utf-8').read()
a=s.index('/*I18N_DICT_START*/')+len('/*I18N_DICT_START*/');b=s.index('/*I18N_DICT_END*/')
s=s[:a]+js+s[b:]
open(p,'w',encoding='utf-8').write(s)
print('Einträge',len(rows),'Bytes',len(js))
