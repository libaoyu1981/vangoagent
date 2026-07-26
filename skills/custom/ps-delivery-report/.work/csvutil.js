// 健壮的流式 CSV 读取：正确处理带引号字段内的逗号与换行（导出的明细里 送货地址/备注 等列含换行）。
const fs = require('fs');

// 逐条 record 回调；record 为字段数组。支持 RFC4180 引号转义与跨物理行的引号字段。
function readCsvRecords(file, onRecord) {
  return new Promise((resolve, reject) => {
    const stream = fs.createReadStream(file, { encoding: 'utf8' });
    let field = '';
    let record = [];
    let inQ = false;
    let started = false; // 是否已进入某条 record（用于区分空行）
    let pendingCR = false;

    function endField() { record.push(field); field = ''; }
    function endRecord() { endField(); onRecord(record); record = []; started = false; }

    stream.on('data', (chunk) => {
      for (let i = 0; i < chunk.length; i++) {
        const ch = chunk[i];
        if (inQ) {
          if (ch === '"') {
            if (chunk[i + 1] === '"') { field += '"'; i++; }
            else inQ = false;
          } else field += ch;
          started = true;
          continue;
        }
        if (ch === '"') { inQ = true; started = true; }
        else if (ch === ',') { endField(); started = true; }
        else if (ch === '\r') { pendingCR = true; endRecord(); }
        else if (ch === '\n') { if (pendingCR) { pendingCR = false; } else { endRecord(); } }
        else { field += ch; started = true; pendingCR = false; }
      }
    });
    stream.on('end', () => {
      if (started || field !== '' || record.length) endRecord();
      resolve();
    });
    stream.on('error', reject);
  });
}

// 读表头+按列名取值的高阶封装。onRow(obj, rowIndex)；返回总行数。
async function readCsvObjects(file, onRow) {
  let header = null;
  let idx = 0;
  await readCsvRecords(file, (rec) => {
    if (!header) {
      header = rec.map((h) => h.replace(/^﻿/, ''));
      return;
    }
    // 跳过完全空的行
    if (rec.length === 1 && rec[0] === '') return;
    const obj = {};
    for (let i = 0; i < header.length; i++) obj[header[i]] = rec[i] === undefined ? '' : rec[i];
    onRow(obj, idx++);
  });
  return idx;
}

module.exports = { readCsvRecords, readCsvObjects };
