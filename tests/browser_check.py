"""Browser check against the running preview (real DB). Creates a throw-away user and removes it at the end.

    python tests/browser_check.py https://<preview-host>
"""
import asyncio
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import database
from playwright.async_api import async_playwright

BASE = sys.argv[1].rstrip('/')
SHOTS = '/home/ubuntu/screenshots'
NAME = f'browser{int(time.time()) % 100000}'


def db_cleanup(uid):
    c = database.connect()
    try:
        cur = c.cursor()
        for sql in ('DELETE FROM book_items WHERE book_id IN (SELECT id FROM books WHERE user_id=%s)',
                    'DELETE FROM books WHERE user_id=%s', 'DELETE FROM progress WHERE user_id=%s',
                    'DELETE FROM logs WHERE user_id=%s', 'DELETE FROM tests WHERE user_id=%s',
                    'DELETE FROM plans WHERE user_id=%s', 'DELETE FROM meanings WHERE owner_id=%s',
                    'DELETE FROM users WHERE id=%s'):
            cur.execute(sql, (uid,))
        c.commit()
    finally:
        database.release(c)


async def diagnose(page):
    steps = 0
    while '초기 진단 결과' not in await page.content():
        steps += 1
        assert steps < 40, 'diagnosis loop'
        n = await page.locator('.option').count()
        if n:
            await page.locator('.option').nth(1 if steps % 3 else 0).click()
        await page.click('#go')
        await page.wait_for_load_state('networkidle')
    return steps


async def main():
    os.makedirs(SHOTS, exist_ok=True)
    errors = []
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path='/usr/bin/chromium', args=['--no-sandbox'])
        ctx = await b.new_context(viewport={'width': 1366, 'height': 850}, ignore_https_errors=True)
        page = await ctx.new_page()
        page.on('console', lambda m: errors.append(m.text) if m.type == 'error' else None)
        page.on('pageerror', lambda e: errors.append(str(e)))
        await page.goto(BASE + '/auth')
        await page.screenshot(path=f'{SHOTS}/01_auth_desktop.png', full_page=True)
        await page.fill('input[name=name]', NAME)
        await page.fill('input[name=password]', 'password123')
        await page.click('button[value=register]')
        await page.wait_for_url('**/diagnosis')
        await page.screenshot(path=f'{SHOTS}/02_diagnosis_desktop.png', full_page=True)
        steps = await diagnose(page)
        await page.screenshot(path=f'{SHOTS}/03_diagnosis_result_desktop.png', full_page=True)
        await page.goto(BASE + '/')
        await page.screenshot(path=f'{SHOTS}/04_home_desktop.png', full_page=True)
        print('diagnosis steps', steps)
        # keyboard shortcuts: new-word bundle -> start -> press 3 to rate
        await page.goto(BASE + '/learn')
        if await page.locator('text=인출 연습 시작').count():
            await page.screenshot(path=f'{SHOTS}/05_bundle_desktop.png', full_page=True)
            await page.click('text=인출 연습 시작')
            await page.wait_for_load_state('networkidle')
        await page.screenshot(path=f'{SHOTS}/06_learn_desktop.png', full_page=True)
        await page.keyboard.press('Space')   # start retrieval practice
        await page.keyboard.press('Space')   # reveal the answer
        await page.wait_for_timeout(200)
        await page.screenshot(path=f'{SHOTS}/06b_learn_revealed_desktop.png', full_page=True)
        await page.keyboard.press('3')       # grade with the keyboard
        await page.wait_for_load_state('networkidle')
        await page.wait_for_timeout(300)
        url = page.url
        print('after key 3 ->', url)
        await page.screenshot(path=f'{SHOTS}/07_learn_after_rate_desktop.png', full_page=True)
        # iPad portrait and landscape
        for name, vp, mob in (('ipad_portrait', (768, 1024), True), ('ipad_landscape', (1024, 768), True)):
            ip = await b.new_context(viewport={'width': vp[0], 'height': vp[1]}, is_mobile=mob, has_touch=True, ignore_https_errors=True)
            pg = await ip.new_page()
            await pg.goto(BASE + '/auth')
            await pg.fill('input[name=name]', NAME)
            await pg.fill('input[name=password]', 'password123')
            await pg.click('button[value=login]')
            await pg.wait_for_url(BASE + '/')
            await pg.screenshot(path=f'{SHOTS}/08_home_{name}.png', full_page=True)
            await pg.goto(BASE + '/learn')
            if await pg.locator('text=인출 연습 시작').count():
                await pg.click('text=인출 연습 시작')
                await pg.wait_for_load_state('networkidle')
            await pg.screenshot(path=f'{SHOTS}/09_learn_{name}.png', full_page=True)
            await pg.goto(BASE + '/books')
            await pg.screenshot(path=f'{SHOTS}/10_books_{name}.png', full_page=True)
            await ip.close()
        await b.close()
    print('console errors:', errors[:5])
    # cleanup: find the user by name
    c = database.connect()
    cur = c.cursor()
    cur.execute('SELECT id FROM users WHERE name=%s', (NAME,))
    row = cur.fetchone()
    uid = row['id'] if row else None
    cur.execute('SELECT COUNT(*) n FROM logs WHERE user_id=%s', (uid,))
    n = cur.fetchone()['n'] if uid else 0
    database.release(c)
    if uid:
        db_cleanup(uid)
    print('user', NAME, 'logs recorded by keyboard rating:', n)


asyncio.run(main())
