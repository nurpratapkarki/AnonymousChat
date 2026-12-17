import os, re, shutil, sys

def locate(name):
    for root, dirs, names in os.walk('.'):
        dirs[:] = [d for d in dirs if d not in ('node_modules', '.git')]
        if name in names:
            return os.path.join(root, name)
    sys.exit('Not found: ' + name + ' (run this from your project folder)')

CSS, JS = locate('style.css'), locate('app.js')
css = open(CSS, encoding='utf-8').read()
js = open(JS, encoding='utf-8').read()

NEW_JS = """const now = Date.now();
    const last = [...log.querySelectorAll('.message-row')].pop();
    const gap = last ? now - Number(last.dataset.sent) : 0;
    row.dataset.sent = now;

    if (gap >= 10 * 60 * 1000) {
      const stamp = document.createElement('div');
      stamp.className = 'time-separator';
      stamp.textContent = row.dataset.time;
      append(stamp);
    }

    append(row);

    // Group quick back-to-back messages from the same person
    if (last && last === row.previousElementSibling &&
        last.classList.contains(side) && gap < 60 * 1000) {
      last.classList.add('has-next');
      row.classList.add('has-prev');
      scrollDown();
    }

    """

NEW_CSS = """
/* Timestamps only after a 10 minute gap */
.message-row::after { display: none; }
.message-row.failed::after { display: block; content: "Not sent"; }

.time-separator {
  align-self: center;
  margin: 14px 0 6px;
  font: 500 11px/1 var(--sans);
  opacity: 0.5;
}
"""

if 'MESSAGE BUBBLES, TOOLS AND REACTIONS' not in css:
    sys.exit('Run fix_bubbles.py first. Nothing changed.')

changed = []

if "'time-separator'" not in js:
    pattern = r"const stacked = append\(row\);.*?(?=if \(messageId\) \{\s*messageNodes\.set)"
    js, count = re.subn(pattern, lambda m: NEW_JS, js, count=1, flags=re.S)
    if not count:
        sys.exit('app.js looks different than expected. Nothing changed.')
    changed.append((JS, js))

if '.time-separator' not in css:
    changed.append((CSS, css + NEW_CSS))

for path, text in changed:
    shutil.copy(path, path + '.before-timestamps')
    open(path, 'w', encoding='utf-8').write(text)
    print('Patched', path)

if not changed:
    print('Already up to date.')