"""Local acceptance: Chromium + HTTP + SQLite. Provider response is a fixture."""
import os
import sys
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch
from playwright.sync_api import sync_playwright, expect

sys.path.insert(0, str(Path(__file__).parents[1]))
import db


def main():
    output = Path(os.environ.get('WORKFORCE_EVIDENCE', 'evidence')).resolve()
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        db.DB_PATH = Path(tmp) / 'test.db'
        import server
        from http.server import ThreadingHTTPServer
        http = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        thread = threading.Thread(target=http.serve_forever, daemon=True)
        thread.start()
        origin = 'http://127.0.0.1:' + str(http.server_port)
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(executable_path=os.environ.get('CHROMIUM_PATH', '/usr/bin/chromium'), args=['--no-sandbox'])
                page = browser.new_page(viewport={'width':1440,'height':1000})
                errors = []
                page.on('pageerror', lambda e: errors.append(str(e)))
                page.goto(origin)
                expect(page.locator('#cost')).to_have_text('Unmetered')
                expect(page.locator('#workspace')).to_contain_text('Acme')
                with patch.dict(os.environ, {'AGENTIC_ENABLE_PROVIDER':'0'}):
                    page.get_by_label('Delegation goal').fill('Research a market')
                    page.get_by_role('button',name='Delegate').click()
                    expect(page.locator('#delegations')).to_contain_text('Draft provider not configured and enabled')
                    expect(page.locator('#delegations')).to_contain_text('FAILED')
                page.screenshot(path=str(output/'provider-disabled.png'),full_page=True)
                with patch('engine.execute_task',return_value='Fixture deliverable: <script>not executable</script>'):
                    page.get_by_label('Delegation goal').fill('Launch campaign and send email to all leads')
                    page.get_by_role('button',name='Delegate').click()
                    expect(page.get_by_role('button',name='Approve only')).to_be_visible()
                    expect(page.locator('#delegations')).to_contain_text('Fixture deliverable: <script>not executable</script>')
                    page.get_by_role('button',name='Approve only').click()
                    expect(page.locator('#delegations')).to_contain_text('Approved; no external action connector configured')
                    expect(page.locator('#approvals')).to_contain_text('No actions waiting')
                page.locator('#artifactList').get_by_role('button',name='Revise').first.click()
                page.locator('#artifactList textarea').fill('Revised fixture')
                page.get_by_role('button',name='Save revision').click()
                expect(page.locator('#artifactList')).to_contain_text('Revised fixture')
                page.locator('#artifactList').get_by_role('button',name='Version history').first.click()
                expect(page.locator('#artifactList')).to_contain_text('Version 1')
                page.get_by_label('Knowledge title').fill('Internal test note')
                page.get_by_label('Knowledge content').fill('A persisted test value')
                page.get_by_role('button',name='Add',exact=True).click()
                expect(page.locator('#brain')).to_contain_text('A persisted test value')
                page.reload()
                expect(page.locator('#brain')).to_contain_text('A persisted test value')
                expect(page.locator('#delegations')).to_contain_text('Approved; no external action connector configured')
                page.get_by_role('link',name='Delegations').click()
                assert page.url.endswith('#delegationSection')
                page.screenshot(path=str(output/'desktop.png'),full_page=True)
                page.set_viewport_size({'width':390,'height':844})
                page.goto(origin)
                expect(page.locator('#delegations')).to_contain_text('BLOCKED')
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), 'Mobile page overflows horizontally'
                page.screenshot(path=str(output/'mobile.png'),full_page=True)
                response=page.request.post(origin+'/api/approvals/bogus/unknown',data={})
                assert response.status==400
                response=page.request.post(origin+'/api/delegations',data={'goal':42})
                assert response.status==400
                response=page.request.post(origin+'/api/approvals/bogus/approve',data={})
                assert response.status==404
                assert not errors, errors
                browser.close()
        finally:
            http.shutdown(); http.server_close(); thread.join(); server.conn.close()
    print('PASS: local Chromium delegation failure, fixture draft, approval block, knowledge persistence, navigation, mobile layout and invalid API requests')

if __name__ == '__main__':
    main()
