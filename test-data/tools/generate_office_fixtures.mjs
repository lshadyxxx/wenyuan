/** Generate XLSX/PPTX upload fixtures using bundled @oai/artifact-tool.
 * CODEX_RUNTIME_NODE_MODULES can point to a different supplied package root.
 * Re-running skips existing outputs unless --overwrite is supplied.
 */
import fs from 'node:fs/promises';
import path from 'node:path';
import os from 'node:os';
import { fileURLToPath, pathToFileURL } from 'node:url';
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const moduleRoot = process.env.CODEX_RUNTIME_NODE_MODULES ?? path.join(os.homedir(), '.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules');
process.env.RUNTIME_NODE_MODULES ??= moduleRoot;
const { Workbook, SpreadsheetFile, Presentation, PresentationFile } = await import(pathToFileURL(path.join(moduleRoot, '@oai/artifact-tool/dist/artifact_tool.mjs')).href);
const source = JSON.parse(await fs.readFile(path.join(root, 'expected/01-basic-formats.json'), 'utf8'));
const overwrite = process.argv.includes('--overwrite');
const qa = process.env.FIXTURE_QA_DIR ?? path.join(os.tmpdir(), 'wenyuan-basic-fixtures-qa');
await fs.mkdir(qa, { recursive: true });
const exists = async p => fs.access(p).then(() => true, () => false);
const font = 'Microsoft YaHei';
const headers = ['物料编号', '名称', '数量', '单价（元）', '金额（元）', '备注'];

const xlsxPath = path.join(root, 'xlsx/01-procurement-items.xlsx');
if (!(await exists(xlsxPath)) || overwrite) {
  const wb = Workbook.create();
  const sheet = wb.worksheets.add('物料明细');
  const types = wb.worksheets.add('字段类型');
  sheet.showGridLines = false;
  sheet.getRange('A2').values = [['设备维护采购清单']];
  sheet.getRange('A3').values = [['WK-BASIC-001 全部业务数据为虚构']];
  sheet.getRange('A4:F4').values = [headers];
  sheet.getRange('A5:F9').values = source.items.map(r => [r.id,r.name,r.quantity,r.unit_price,null,r.note || null]);
  sheet.getRange('E5:E9').formulas = source.items.map((_,i) => [`=C${i+5}*D${i+5}`]);
  sheet.getRange('A10').values = [['合计']];
  sheet.getRange('C10').formulas = [['=SUM(C5:C9)']];
  sheet.getRange('E10').formulas = [['=SUM(E5:E9)']];
  sheet.getRange('A2:F10').format.font = {name:font,size:11,color:'#172B3A'};
  sheet.getRange('A2').format.font = {name:font,size:16,bold:true};
  sheet.getRange('A4:F4').format = {fill:'#245E75',font:{name:font,size:11,color:'#FFFFFF',bold:true},rowHeight:34};
  sheet.getRange('A5:F9').format.rowHeight = 48;
  sheet.getRange('A5:F9').format.wrapText = true;
  sheet.getRange('A4:F10').format.verticalAlignment = 'center';
  sheet.getRange('D5:E10').setNumberFormat('#,##0.00');
  sheet.getRange('C5:C10').setNumberFormat('0');
  sheet.getRange('A10:F10').format.fill = '#EFF4F7';
  sheet.getRange('A10:F10').format.font.bold = true;
  for (const [column,width] of [['A',17],['B',19],['C',10],['D',15],['E',15],['F',49]]) sheet.getRange(`${column}2:${column}10`).format.columnWidth = width;
  sheet.freezePanes.freezeRows(4);
  types.showGridLines = false;
  types.getRange('A1:C9').values = [
    ['字段','值','核对含义'],
    ['测试编号','WK-BASIC-001','文本标识'],
    ['记录日期',new Date('2026-10-25T00:00:00Z'),'日期型值'],
    ['验收通过',false,'布尔型 false'],
    ['确认数量',0,'数值 0'],
    ['未填备注',null,'空白单元格'],
    ['不适用','N/A','普通文本'],
    ['示例比例',0.125,'应显示 12.5%'],
    ['设备型号','00123','文本保留前导零'],
  ];
  types.getRange('A1:C9').format.font = {name:font,size:11,color:'#172B3A'};
  types.getRange('A1:C1').format = {fill:'#245E75',font:{name:font,size:11,bold:true,color:'#FFFFFF'}};
  types.getRange('A1:C9').format.rowHeight = 30;
  types.getRange('A1:A9').format.columnWidth = 19;
  types.getRange('B1:B9').format.columnWidth = 24;
  types.getRange('C1:C9').format.columnWidth = 34;
  types.getRange('B3').setNumberFormat('yyyy-mm-dd');
  types.getRange('B8').setNumberFormat('0.0%');
  types.getRange('B9').setNumberFormat('@');
  wb.recalculate();
  if (sheet.getRange('E10').values[0][0] !== source.expected_amount_total) throw new Error('Incorrect amount total');
  if (sheet.getRange('C10').values[0][0] !== source.expected_quantity_total) throw new Error('Incorrect quantity total');
  console.log((await wb.inspect({kind:'table',range:'物料明细!A4:F10',include:'values,formulas',tableMaxRows:7,tableMaxCols:6,maxChars:2200})).ndjson);
  for (const name of ['物料明细','字段类型']) {
    const blob = await wb.render({sheetName:name,range:name==='物料明细'?'A1:F11':'A1:C10',scale:1.5,format:'png'});
    await fs.writeFile(path.join(qa,`xlsx-${name}.png`),new Uint8Array(await blob.arrayBuffer()));
  }
  await (await SpreadsheetFile.exportXlsx(wb)).save(xlsxPath);
  await fs.rm(xlsxPath + '.inspect.ndjson', {force:true});
  console.log('WRITE',xlsxPath);
}

const pptxPath = path.join(root, 'pptx/01-equipment-briefing.pptx');
if (!(await exists(pptxPath)) || overwrite) {
  const p = Presentation.create({slideSize:{width:1280,height:720}});
  p.theme.defaultFont = font;
  function text(s,value,x,y,w,h,size=26,bold=false){
    const shape=s.shapes.add({geometry:'textbox',position:{left:x,top:y,width:w,height:h},fill:'none',line:{fill:'none',width:0}});
    shape.text=value; shape.text.style={typeface:font,fontSize:size,bold,color:'#172B3A'}; return shape;
  }
  function page(title,n){const s=p.slides.add();s.background.fill='#FFFFFF';text(s,title,64,40,1152,70,38,true);text(s,`WK-BASIC-001  合成测试数据  ${n}/3`,64,661,1152,30,17);return s;}
  const s1=page('设备维护与采购安排',1);
  text(s1,'星河实验室计划于2026年11月完成设备维护。',64,155,1152,60,30);
  text(s1,'采购总额 2514.00 元，共 5 条物料记录。',64,245,1152,60,30);
  text(s1,'验收误差 ≤ 0.50 °C，连续运行不少于24小时。',64,335,1152,60,30);
  text(s1,'异常处理：编号、数量或金额不一致时暂停验收。',64,425,1152,60,28);
  text(s1,'全部业务数据均为虚构。',64,535,1152,44,22);
  const s2=page('采购明细',2);
  const vals=[headers.slice(0,5),...source.items.map(r=>[r.id,r.name,r.quantity,r.unit_price.toFixed(2),r.amount.toFixed(2)]),['合计','',51,'','2514.00']];
  const table=s2.tables.add({rows:7,columns:5,left:64,top:155,width:1152,height:420,columnWidths:[228,300,120,252,252],values:vals});
  table.cells.block({row:0,column:0,rowCount:7,columnCount:5}).assign({textStyle:{typeface:font,fontSize:23,color:'#172B3A'},margins:{left:12,right:12,top:10,bottom:10}});
  table.cells.block({row:0,column:0,rowCount:1,columnCount:5}).assign({fill:'#245E75',textStyle:{typeface:font,fontSize:23,bold:true,color:'#FFFFFF'}});
  table.cells.block({row:6,column:0,rowCount:1,columnCount:5}).assign({fill:'#EFF4F7',textStyle:{typeface:font,fontSize:23,bold:true,color:'#172B3A'}});
  table.borders.assign({style:'solid',fill:'#B6C3CC',width:1});
  const s3=page('巡检图片与待处理事项',3);
  s3.images.add({blob:new Uint8Array(await fs.readFile(path.join(root,'png/01-equipment-inspection.png'))),contentType:'image/png',alt:'设备巡检记录与区域示意',fit:'contain',position:{left:64,top:145,width:790,height:510}});
  text(s3,'设备 EQ-003\n\n实测温度 23.6 °C\n\n当前状态 待校准\n\n机房A连接控制室',895,180,310,360,25);
  for(const [i,s] of p.slides.items.entries()){const blob=await p.export({slide:s,format:'png',scale:1});await fs.writeFile(path.join(qa,`pptx-${i+1}.png`),new Uint8Array(await blob.arrayBuffer()));}
  const skill=path.join(os.homedir(),'.codex/plugins/cache/openai-primary-runtime/presentations/26.1015.12040/skills/presentations');
  const staging = path.join(root, 'tools/.fixture-build');
  await fs.mkdir(staging,{recursive:true});
  const candidate=path.join(staging,'candidate.pptx');
  await (await PresentationFile.exportPptx(p)).save(candidate);
  const {finalizePresentation}=await import(pathToFileURL(path.join(skill,'container_tools/artifact_tool_utils.mjs')).href);
  const result=await finalizePresentation({workspaceDir:root,candidatePath:candidate,finalPath:pptxPath,pythonExecutable:process.env.FIXTURE_PYTHON ?? path.join(os.homedir(),'.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe'),integrityValidatorPath:path.join(skill,'container_tools/inspect_presentation_package_integrity.py'),layoutValidatorPath:path.join(skill,'container_tools/inspect_presentation_layout_geometry.py'),explicitTotalSlideCount:3,requiredNativeTableOwnerSlides:[2],layoutArgs:['--expected-slide-size-emu','12192000,6858000','--validate-heading-fit','--require-native-table-slide','2'],fontPolicy:{basis:'design',families:[font]},verifyArtifactToolImport:true,receiptPath:path.join(staging,'pptx-validation.json')});
  await fs.copyFile(path.join(staging,'pptx-validation.json'),path.join(qa,'pptx-validation.json'));
  await fs.rm(pptxPath + '.inspect.ndjson',{force:true});
  console.log('WRITE',pptxPath,JSON.stringify(result));
  await fs.rm(staging,{recursive:true,force:true});
}
console.log('QA',qa);
