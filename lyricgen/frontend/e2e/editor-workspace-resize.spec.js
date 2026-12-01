import { test, expect } from '@playwright/test';
import { installEditorHarness, createSyntheticWav, drag } from './editor-harness';
const name = 'Ajustar ancho de vista previa y editor';
const storageKey = 'genly_editor_preview_share';
async function open(page) {
  await page.addLocatorHandler(page.getByRole('dialog',{name:'Nuevo editor de letras'}), async dialog=>dialog.getByRole('button',{name:'Cancelar',exact:true}).click());
  const harness = await installEditorHarness(page, { editorV2: true, preserveStorage: true, segments: [
    { segment_id: 'a', start: 0, end: 2, text: 'Texto para escuchar y corregir' },
    { segment_id: 'b', start: 3, end: 5, text: 'Segunda frase de prueba' },
  ] });
  await page.route('**/e2e/audio.wav', route => route.fulfill({contentType:'audio/wav', body:createSyntheticWav({durationSeconds:30})}));
  await page.setViewportSize({width:1920,height:1080});
  await page.goto(`/videos/${harness.jobId}/edit-lyrics`);
  await page.getByRole('button',{name:/4 Lyrics/}).click();
  await expect(page.getByTestId('native-lyric-preview').getByRole('img')).toHaveAttribute('aria-busy','false',{timeout:20000});
  await expect(page.getByRole('separator',{name,exact:true})).toBeVisible();
  await expect.poll(async()=>(await page.getByTestId('wizard-preview-stage').boundingBox()).width).toBeGreaterThan(600);
  return harness;
}
const panels = page => ({preview:page.getByTestId('wizard-preview-stage'), editor:page.locator('.wizard-controls-panel')});
async function move(page, pixels) {
  const box = await page.getByRole('separator',{name,exact:true}).boundingBox();
  await drag(page, {x:box.x+box.width/2,y:box.y+80}, {x:box.x+box.width/2+pixels,y:box.y+80});
}
test('both panels resize without replacing audio or saving lyrics and retain their split on reload', async ({page}, info) => {
  const harness = await open(page);
  const {preview,editor} = panels(page);
  const left = (await preview.boundingBox()).width, right = (await editor.boundingBox()).width;
  await page.evaluate(()=>{window.__audioBeforeResize=document.querySelector('audio');});
  await page.getByRole('button',{name:'Reproducir',exact:true}).click();
  await expect.poll(()=>page.locator('audio').evaluate(a=>!a.paused&&a.currentTime>0)).toBe(true);
  await move(page,160);
  await expect.poll(async()=>(await preview.boundingBox()).width-left).toBeCloseTo(160,0);
  expect((await editor.boundingBox()).width).toBeCloseTo(right-160,0);
  await move(page,-300);
  await expect.poll(async()=>(await editor.boundingBox()).width-right).toBeCloseTo(140,0);
  expect(await page.evaluate(()=>window.__audioBeforeResize===document.querySelector('audio'))).toBe(true);
  expect(await page.locator('audio').evaluate(a=>a.paused)).toBe(false);
  await page.getByRole('button',{name:'Pausar',exact:true}).click();
  expect(harness.saves).toHaveLength(0);
  const saved = await page.getByRole('separator',{name,exact:true}).getAttribute('aria-valuenow');
  await page.screenshot({path:info.outputPath('flexible-editor-preview.png')});
  await page.reload();
  await page.getByRole('button',{name:/4 Lyrics/}).click();
  await expect(page.getByRole('separator',{name,exact:true})).toHaveAttribute('aria-valuenow',saved);
  await expect(page.getByRole('textbox',{name:'Letra de la línea 1',exact:true})).toHaveValue('Texto para escuchar y corregir');
  expect(harness.saves).toHaveLength(0);
});
test('keyboard limits, pointer cancellation, reset and responsive stacking preserve the text', async ({page}) => {
  const harness = await open(page);
  const handle = page.getByRole('separator',{name,exact:true});
  const {preview,editor} = panels(page);
  const text = page.getByRole('textbox',{name:'Letra de la línea 1',exact:true});
  await text.fill('Texto editado antes de ajustar');
  await handle.focus();
  await handle.press('ArrowRight');await expect(handle).toHaveAttribute('aria-valuenow','47');
  await handle.press('Home');expect((await preview.boundingBox()).width).toBeGreaterThanOrEqual(279.9);
  await handle.press('End');expect((await editor.boundingBox()).width).toBeGreaterThanOrEqual(399.9);
  await handle.dblclick();await expect(handle).toHaveAttribute('aria-valuenow','45');
  const saved = await page.evaluate(key=>localStorage.getItem(key),storageKey);
  const box = await handle.boundingBox();
  await page.mouse.move(box.x+6,box.y+80);await page.mouse.down();await page.mouse.move(box.x+106,box.y+80);
  await handle.dispatchEvent('pointercancel',{pointerId:1});await page.mouse.up();
  await expect(handle).toHaveAttribute('aria-valuenow','45');
  expect(await page.evaluate(key=>localStorage.getItem(key),storageKey)).toBe(saved);
  await page.setViewportSize({width:1024,height:900});await expect(handle).toBeHidden();
  const p = await preview.boundingBox(), e = await editor.boundingBox();expect(e.y).toBeGreaterThanOrEqual(p.y+p.height);
  await page.getByRole('button',{name:'Pantalla completa',exact:true}).click();
  await expect.poll(()=>page.evaluate(()=>document.fullscreenElement?.dataset.testid)).toBe('wizard-preview-stage');
  expect((await preview.boundingBox()).width).toBeGreaterThanOrEqual(1023);
  await page.getByRole('button',{name:'Salir de pantalla completa',exact:true}).click();
  await expect.poll(()=>page.evaluate(()=>document.fullscreenElement===null)).toBe(true);
  await page.setViewportSize({width:390,height:844});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBe(true);
  await expect(text).toHaveValue('Texto editado antes de ajustar');
  await page.setViewportSize({width:1920,height:1080});await expect(handle).toHaveAttribute('aria-valuenow','45');
  await expect.poll(()=>harness.saves.some(save=>save.segments[0].text==='Texto editado antes de ajustar'&&save.segments[0].start===0&&save.segments[0].end===2)).toBe(true);
});
test('the widest monitor keeps playback reachable on a short desktop', async ({page}) => {
  const harness = await open(page);
  const stage = page.getByTestId('wizard-preview-stage');
  await page.setViewportSize({width:1920,height:720});
  const handle = page.getByRole('separator',{name,exact:true});
  await handle.focus();await handle.press('End');
  await expect.poll(()=>stage.evaluate(node=>node.scrollHeight>node.clientHeight)).toBe(true);
  await stage.hover();await page.mouse.wheel(0,2000);
  const play = page.getByRole('button',{name:'Reproducir',exact:true});
  await expect(play).toBeInViewport({ratio:1});
  await play.click();await expect.poll(()=>page.locator('audio').evaluate(audio=>!audio.paused&&audio.currentTime>0)).toBe(true);
  await page.getByRole('button',{name:'Pausar',exact:true}).click();
  expect(harness.saves).toHaveLength(0);
});
