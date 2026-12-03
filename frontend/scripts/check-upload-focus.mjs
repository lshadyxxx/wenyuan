/** Run with an ego-browser Page already on a KB detail page.
 * No upload is submitted. The caller owns its taskSpace and finish().
 */
export async function checkUploadFocus(page) {
  const results = []
  for (const width of [1440, 375]) {
    await page.cdp('Emulation.setDeviceMetricsOverride', { width, height: 900, deviceScaleFactor: 1, mobile: width === 375 })
    await page.focus('loc=role:button[name="上传文件"]')
    await page.keyboard.press('Enter')
    await page.waitForSelector('.live-upload-form', { state: 'visible' })
    const initial = await page.evaluate(() => ({ inside: !!document.activeElement.closest('.live-upload-form'), role: document.activeElement.getAttribute('role') }))
    const trail = []
    for (const key of ['Tab', 'Shift+Tab']) {
      for (let i = 0; i < 18; i++) {
        await page.keyboard.press(key)
        trail.push(await page.evaluate(() => !!document.activeElement.closest('.live-upload-form')))
      }
    }
    await page.evaluate(() => document.querySelector('button[aria-label="发起新对话"]').focus())
    const guarded = await page.evaluate(() => !!document.activeElement.closest('.live-upload-form'))
    await page.keyboard.press('Escape')
    await page.waitForFunction(() => !document.querySelector('.live-upload-form')?.checkVisibility())
    const escapeRestore = await page.evaluate(() => document.activeElement.textContent?.trim() === '上传文件')
    await page.keyboard.press('Enter')
    await page.waitForSelector('.live-upload-form', { state: 'visible' })
    await page.click('.live-upload-form .modal-footer button[type=button]')
    await page.waitForFunction(() => !document.querySelector('.live-upload-form')?.checkVisibility())
    const closeRestore = await page.evaluate(() => document.activeElement.textContent?.trim() === '上传文件')
    results.push({ width, initial, keys: trail.length, allInside: trail.every(Boolean), guarded, escapeRestore, closeRestore })
  }
  const passed = results.every(r => r.initial.inside && r.initial.role === 'dialog' && r.allInside && r.guarded && r.escapeRestore && r.closeRestore)
  if (!passed) throw new Error('Upload keyboard focus regression: ' + JSON.stringify(results))
  return { passed, results }
}