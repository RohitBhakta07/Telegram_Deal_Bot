import sys
sys.stdout.reconfigure(encoding='utf-8')
from scraper.browser_pool import new_context

url = 'https://dl.flipkart.com/s/IIm7jzNNNN'
ctx = new_context()
try:
    page = ctx.new_page()
    page.goto(url, timeout=40000, wait_until='networkidle')
    imgs = page.evaluate("""() => {
        return Array.from(document.querySelectorAll('img'))
            .map(i => ({src: i.src, alt: i.alt, w: i.naturalWidth, h: i.naturalHeight, class: i.className}))
            .filter(i => i.src && i.src.includes('rukminim') && !i.src.includes('svg'));
    }""")
    print('Product images found:', len(imgs))
    for i in imgs[:10]:
        print('  >', i)
finally:
    ctx.close()
