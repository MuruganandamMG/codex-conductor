"""Regenerate README diagrams: python -m pip install Pillow; python docs/render_readme.py.

Documentation tooling only. Pillow is not an application dependency.
"""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent
OUT = ROOT / 'images'
OUT.mkdir(exist_ok=True)
BG, SURFACE, EDGE = '#10191c', '#19272b', '#355057'
INK, MUTED, MINT, AMBER = '#edf5f1', '#a4b9b9', '#91ddbc', '#f0c87d'
FONT = Path('C:/Windows/Fonts')


def font(size, bold=False):
    for candidate in (FONT / ('segoeuib.ttf' if bold else 'segoeui.ttf'),
                      Path('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf' if bold else
                           '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf')):
        if candidate.exists(): return ImageFont.truetype(str(candidate),size)
    return ImageFont.load_default(size=size)


STAGES = [('PLAN','Read-only inspection','Scoped tasks + checks'),
          ('APPROVE','Human decision','Exact plan hash'),
          ('WORKERS','Managed worktrees','Parallel when verified'),
          ('CHECK / REPAIR','Approved checks','Repairs within budget'),
          ('REVIEW','Independent review','Candidate-bound evidence'),
          ('CANDIDATE','Managed integration','Patch + JSON report')]
NOTES = ['Inspect the request and prepare a plan without editing product files.',
         'Pause for human approval of the exact plan hash before writable workers start.',
         'Execute approved tasks in isolated worktrees, with live per-worker visibility.',
         'Run checks and repair failures within the approved limits.',
         'Review the candidate against requirements and recorded check evidence.',
         'Inspect the exported patch and JSON report before choosing to apply changes.']


def frame(stage, tick):
    im = Image.new('RGB',(1320,570),BG)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((28,28,1292,542),radius=22,outline=EDGE,width=2)
    d.text((54,48),'C / F',font=font(24,True),fill=MINT)
    d.text((150,52),'CODEX CONDUCTOR',font=font(20,True),fill=INK)
    d.text((1000,54),'POWERSHELL  /  LOCAL',font=font(16),fill=MUTED)
    d.text((54,101),'One terminal. Every stage in view.',font=font(49,True),fill=INK)
    d.text((57,170),'Ask inline. Approve the plan. Follow the work. Review the patch.',font=font(23),fill=MUTED)
    for index,(title,line1,line2) in enumerate(STAGES):
        x,y=54+index*204,239
        accent=AMBER if index == 1 else MINT
        active=index == stage
        d.rounded_rectangle((x,y,x+190,y+148),radius=10,fill=SURFACE,outline=accent if active else EDGE,width=3 if active else 1)
        d.text((x+15,y+14),f'0{index+1}',font=font(18,True),fill=accent if active else MUTED)
        d.text((x+15,y+47),title,font=font(19,True),fill=INK)
        d.text((x+15,y+85),line1,font=font(15),fill=MUTED)
        d.text((x+15,y+111),line2,font=font(14),fill=MUTED)
        if index < 5:
            d.line((x+193,y+73,x+201,y+73),fill=EDGE,width=2)
            d.line((x+197,y+69,x+201,y+73,x+197,y+77),fill=EDGE,width=2)
        if active:
            d.rounded_rectangle((x+15,y+138,x+15+int(158*(tick+1)/4),y+141),radius=1,fill=accent)
    d.text((57,424),'>',font=font(24,True),fill=MINT)
    d.text((87,426),NOTES[stage],font=font(19),fill=INK)
    d.line((55,479,1264,479),fill=EDGE)
    d.text((57,496),'codex-flow',font=font(17,True),fill=MINT)
    d.text((213,496),'Illustrative workflow  /  not a terminal recording',font=font(16),fill=MUTED)
    return im


def stack():
    labels=[('Python','3.12+ runtime','code'),('PowerShell','Windows terminal','terminal'),
            ('Textual','Live terminal UI','grid'),('Git','Managed worktrees','branch'),
            ('SQLite','Durable run state','database'),('Codex CLI','ChatGPT sign-in','terminal')]
    pieces=['<svg xmlns="http://www.w3.org/2000/svg" width="1320" height="122" viewBox="0 0 1320 122" role="img" aria-labelledby="title"><title id="title">Built with Python, PowerShell, Textual, Git, SQLite and Codex CLI</title>']
    for i,(name,description,icon) in enumerate(labels):
        x=i*220
        pieces.append(f'<g transform="translate({x+3} 6)"><rect width="208" height="108" rx="12" fill="{BG}" stroke="{EDGE}"/><g transform="translate(14 15)" fill="none" stroke="{MINT}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">')
        shapes={'code':'<path d="m9 2-7 8 7 8m12-16 7 8-7 8m-8 3 5-26"/>',
                'terminal':'<rect x="0" y="0" width="29" height="22" rx="3"/><path d="m6 6 5 5-5 5m10 0h7"/>',
                'grid':'<rect width="29" height="22" rx="3"/><path d="M0 7h29M14 7v15"/>',
                'branch':'<circle cx="6" cy="3" r="3"/><circle cx="23" cy="3" r="3"/><circle cx="6" cy="21" r="3"/><path d="M6 6v12m0-5h9a8 8 0 0 0 8-7"/>',
                'database':'<ellipse cx="14" cy="4" rx="13" ry="4"/><path d="M1 4v16c0 6 26 6 26 0V4M1 12c0 6 26 6 26 0"/>'}
        pieces.append(shapes[icon]+'</g>')
        pieces.append(f'<text x="14" y="67" font-family="Segoe UI,Arial,sans-serif" font-size="18" font-weight="600" fill="{INK}">{name}</text><text x="14" y="89" font-family="Segoe UI,Arial,sans-serif" font-size="13" fill="{MUTED}">{description}</text></g>')
    pieces.append('</svg>')
    (OUT/'codex-flow-stack.svg').write_text(''.join(pieces),encoding='utf-8')


if __name__ == '__main__':
    frames=[frame(stage,tick) for stage in range(6) for tick in range(4)]
    frames[0].save(OUT/'codex-flow-overview.png',optimize=True)
    palette=frames[4].quantize(colors=128)
    indexed=[im.quantize(palette=palette,dither=Image.Dither.NONE) for im in frames]
    indexed[0].save(OUT/'codex-flow-workflow.gif',save_all=True,append_images=indexed[1:],duration=600,loop=0,optimize=True,disposal=1)
    stack()
    print('Generated static overview, animated workflow, and technology icons.')
