"""Portable, deliberately narrow BIFF8 template editor for dev-change-report.

Keeps original workbook records, names, styles, validations, and other OLE streams.
Unsupported template structures fail closed; no XLSX conversion or Office automation.
"""
from __future__ import annotations

import math
import struct
from pathlib import Path

FREE, END, FAT, DIF = 0xFFFFFFFF, 0xFFFFFFFE, 0xFFFFFFFD, 0xFFFFFFFC
MAGIC = bytes.fromhex('d0cf11e0a1b11ae1')
FIELDS = ('category', 'path', 'subtype', 'module', 'language', 'remark')
HEADERS = ('类别(*)', '明细内容(*)', '小类(*)', '模组', '语言', '备注')
SHEETS = ('导入模板_明细表1', '样例', 'hidden350d3', 'hidden442f9', 'Sheet4')
NAMES = ('hidden33486', 'hidden350d3', 'hidden442f9')
CELL_TYPES = {0x00FD, 0x0201, 0x0203, 0x0204, 0x0205, 0x0006, 0x027E, 0x00BD, 0x00BE, 0x00D6}


def need(ok, message):
    if not ok:
        raise ValueError(message)


def u16(b, at=0):
    return struct.unpack_from('<H', b, at)[0]


def u32(b, at=0):
    return struct.unpack_from('<I', b, at)[0]


def put32(b, at, val):
    struct.pack_into('<I', b, at, val)


def ints(values):
    return struct.pack('<' + 'I' * len(values), *values)


class Compound:
    """CFB v3, 512-byte sectors. Leave all non-Workbook streams untouched."""
    def __init__(self, data):
        need(data[:8] == MAGIC and len(data) % 512 == 0 and len(data) >= 1536,
             '模板不是有效的 OLE .xls 文件')
        need(u16(data, 26) == 3 and u16(data, 28) == 0xFFFE and u16(data, 30) == 9,
             '跨平台入口仅支持 CFB v3 / BIFF8 模板')
        self.header = bytearray(data[:512])
        self.sectors = [bytearray(data[i:i+512]) for i in range(512, len(data), 512)]
        self.fat_ids = [i for i in struct.unpack_from('<109I', self.header, 76) if i != FREE]
        self.dif_ids = []
        nxt = u32(self.header, 68)
        for _ in range(u32(self.header, 72)):
            need(nxt < len(self.sectors) and nxt not in self.dif_ids, 'OLE DIFAT 损坏')
            self.dif_ids.append(nxt)
            vals = struct.unpack('<128I', self.sectors[nxt])
            self.fat_ids.extend(i for i in vals[:-1] if i != FREE)
            nxt = vals[-1]
        need(len(self.fat_ids) == u32(self.header, 44) and len(set(self.fat_ids)) == len(self.fat_ids), 'OLE FAT 损坏')
        need(all(i < len(self.sectors) for i in self.fat_ids), 'OLE FAT 越界')
        self.fat = list(struct.unpack('<' + 'I' * (128 * len(self.fat_ids)), b''.join(self.sectors[i] for i in self.fat_ids)))
        self.dir_ids = self.chain(u32(self.header, 48))
        entries = []
        for sid in self.dir_ids:
            for at in range(0, 512, 128):
                entry = self.sectors[sid][at:at+128]
                length = u16(entry, 64)
                if entry[66] == 2 and 2 <= length <= 64:
                    if entry[:length-2].decode('utf-16-le') in ('Workbook', 'Book'):
                        entries.append((sid, at))
        need(len(entries) == 1, '无法唯一识别 Workbook 流')
        self.dir_sid, self.dir_at = entries[0]
        entry = self.sectors[self.dir_sid][self.dir_at:self.dir_at+128]
        self.size = struct.unpack_from('<Q', entry, 120)[0]
        need(self.size >= 4096, '不支持 mini-stream Workbook 模板')
        self.wb_ids = self.chain(u32(entry, 116))
        need(len(self.wb_ids) * 512 >= self.size, 'Workbook 流长度异常')
        self.workbook = b''.join(self.sectors[i] for i in self.wb_ids)[:self.size]

    def chain(self, sid):
        chain, visited = [], set()
        while sid != END:
            need(sid < len(self.sectors) and sid < len(self.fat) and sid not in visited, 'OLE 扇区链损坏')
            visited.add(sid)
            chain.append(sid)
            sid = self.fat[sid]
        return chain

    def replace(self, wb):
        need(len(wb) >= 4096, 'Workbook 流过短')
        sectors = self.sectors
        fat = self.fat[:len(sectors)]
        need(len(fat) == len(sectors), 'OLE FAT 容量不足')
        # Reuse existing Workbook sectors, grow if necessary, clear old unused sectors.
        n = math.ceil(len(wb) / 512)
        chain = self.wb_ids[:n]
        for sid in self.wb_ids[n:]:
            sectors[sid] = bytearray(512)
            fat[sid] = FREE
        while len(chain) < n:
            chain.append(len(sectors))
            sectors.append(bytearray(512))
            fat.append(FREE)
        for i, sid in enumerate(chain):
            sectors[sid] = bytearray(wb[i*512:(i+1)*512].ljust(512, b'\0'))
            fat[sid] = chain[i+1] if i+1 < n else END
        for sid in self.fat_ids + self.dif_ids:
            sectors[sid] = bytearray(512)
            fat[sid] = FREE
        entry = sectors[self.dir_sid]
        struct.pack_into('<IQ', entry, self.dir_at+116, chain[0], len(wb))
        # Allocate a fresh FAT/DIFAT; reuse old FAT/DIFAT sectors where possible.
        reusable = self.fat_ids + self.dif_ids
        base = len(sectors)
        nf, nd = 1, 0
        while True:
            total = base + max(0, nf + nd - len(reusable))
            new_nf = math.ceil(total / 128)
            new_nd = math.ceil(max(0, new_nf - 109) / 127)
            if (new_nf, new_nd) == (nf, nd):
                break
            nf, nd = new_nf, new_nd
        ids = reusable[:nf+nd]
        while len(ids) < nf+nd:
            ids.append(len(sectors)); sectors.append(bytearray(512)); fat.append(FREE)
        fids, dids = ids[:nf], ids[nf:]
        for sid in fids:
            fat[sid] = FAT
        for sid in dids:
            fat[sid] = DIF
        fat += [FREE] * (nf*128-len(fat))
        for i, sid in enumerate(fids):
            sectors[sid] = bytearray(ints(fat[i*128:(i+1)*128]))
        remaining = fids[109:]
        for i, sid in enumerate(dids):
            vals = remaining[i*127:(i+1)*127]
            vals = vals + [FREE] * (127-len(vals)) + [dids[i+1] if i+1 < nd else END]
            sectors[sid] = bytearray(ints(vals))
        put32(self.header, 44, nf)
        put32(self.header, 68, dids[0] if dids else END)
        put32(self.header, 72, nd)
        self.header[76:512] = ints(fids[:109] + [FREE]*max(0, 109-len(fids)))
        return bytes(self.header) + b''.join(sectors)


def records(data, start=0):
    out, at = [], start
    while at + 4 <= len(data):
        k, n = struct.unpack_from('<HH', data, at)
        need(at+4+n <= len(data) and n <= 8224, 'BIFF8 记录越界')
        out.append((at, k, data[at+4:at+4+n]))
        at += 4+n
        if k == 0x000A:
            return out
    raise ValueError('BIFF8 子流缺少 EOF')


def rec(k, data):
    need(len(data) <= 8224, 'BIFF8 记录过长')
    return struct.pack('<HH', k, len(data)) + data


class SSTReader:
    """Read shared strings, including rich runs and BIFF CONTINUE boundaries."""
    def __init__(self, chunks):
        self.chunks, self.i, self.at = chunks, 0, 0

    def next(self):
        self.i += 1; self.at = 0
        need(self.i < len(self.chunks), 'SST 字符串越界')

    def read(self, n):
        out = bytearray()
        while n:
            if self.at == len(self.chunks[self.i]):
                self.next()
            take = min(n, len(self.chunks[self.i])-self.at)
            out.extend(self.chunks[self.i][self.at:self.at+take]); self.at += take; n -= take
        return bytes(out)

    def string(self):
        length, flag = struct.unpack('<HB', self.read(3))
        need(not flag & ~0x0D, '不支持的 SST 字符串标志')
        rich = u16(self.read(2)) if flag & 8 else 0
        ext = u32(self.read(4)) if flag & 4 else 0
        utf16, wide = bytearray(), bool(flag & 1)
        while length:
            if self.at == len(self.chunks[self.i]):
                self.next(); mode = self.read(1)[0]
                need(mode in (0,1), 'SST CONTINUE 编码异常'); wide = bool(mode)
            unit = 2 if wide else 1
            count = min(length, (len(self.chunks[self.i])-self.at)//unit)
            need(count > 0, 'SST 字符边界异常')
            part = self.read(count*unit)
            utf16.extend(part if wide else part.decode('latin-1').encode('utf-16-le'))
            length -= count
        runs = self.read(rich*4); extra = self.read(ext)
        return (bytes(utf16), runs, extra)


def sst_records(strings, total, start):
    """Serialize SST using complete Unicode strings, CONTINUE records and ExtSST."""
    chunks = [bytearray(struct.pack('<II', total, len(strings)))]
    offsets = []
    current_offset = start
    def new_chunk():
        nonlocal current_offset
        current_offset += 4+len(chunks[-1]); chunks.append(bytearray())
    for text, runs, ext in strings:
        flag = 1 | (8 if runs else 0) | (4 if ext else 0)
        header = struct.pack('<HB', len(text)//2, flag)
        if runs: header += struct.pack('<H',len(runs)//4)
        if ext: header += struct.pack('<I',len(ext))
        entry = header + text + runs + ext
        # Keep one complete string per record segment; avoid interoperability issues
        # with legacy XLS readers when a single string crosses multiple records.
        need(len(entry) <= 8224, '模板存在超长字符串；请使用 Windows 原入口处理')
        if 8224-len(chunks[-1]) < len(entry): new_chunk()
        offsets.append((current_offset+4+len(chunks[-1]), 4+len(chunks[-1])))
        chunks[-1].extend(entry)
    # Choose bucket size so ExtSST itself fits a record.
    bucket = max(8, math.ceil(len(strings)/1027))
    ext = struct.pack('<H', bucket)
    for at, rel in offsets[::bucket]: ext += struct.pack('<IHH',at,rel,0)
    return b''.join(rec(0xFC if i==0 else 0x3C, c) for i,c in enumerate(chunks)) + rec(0xFF, ext)


def text_of(item):
    return item[0].decode('utf-16-le')


class Workbook:
    def __init__(self, data):
        self.ole = Compound(data)
        self.data = self.ole.workbook
        self.global_records = records(self.data)
        need(self.global_records[0][1] == 0x809 and u16(self.global_records[0][2]) == 0x600, '需要 BIFF8 工作簿')
        need(not any(k in (0x2F,) for _,k,_ in self.global_records), '不支持加密模板')
        self.bounds = [(o,b) for o,k,b in self.global_records if k == 0x85]
        self.names = tuple(b[8:8+b[6]*(2 if b[7]&1 else 1)].decode('utf-16-le' if b[7]&1 else 'latin1') for _,b in self.bounds)
        self.visibility = tuple(b[4] for _,b in self.bounds)
        need(self.names == SHEETS and self.visibility == (0,1,1,1,0), '模板工作表名称、顺序或可见性不符合 OA 模板')
        self.sheets = [records(self.data,u32(b)) for _,b in self.bounds]
        gs = self.global_records
        ix = [i for i,(_,k,_) in enumerate(gs) if k == 0xFC]
        need(len(ix)==1, '模板缺少共享字符串表')
        self.sst_start = ix[0]; j=ix[0]+1
        while j<len(gs) and gs[j][1]==0x3C: j+=1
        self.sst_end = j
        if j<len(gs) and gs[j][1]==0xFF: self.sst_end+=1
        stream = SSTReader([b for _,_,b in gs[ix[0]:j]])
        total, unique = struct.unpack('<II',stream.read(8))
        need(unique <= total and unique <= 1000000, '共享字符串表数量异常')
        self.strings = [stream.string() for _ in range(unique)]
        self.cells = []
        for sheet in self.sheets:
            vals = {}
            for _,k,b in sheet:
                if k==0xFD:
                    row,col,xf,idx=struct.unpack('<HHHI',b)
                    need(idx<len(self.strings), '共享字符串索引越界')
                    vals[row,col]=text_of(self.strings[idx])
            self.cells.append(vals)
        self.validate_layout()

    def validate_layout(self):
        need(tuple(self.cells[0].get((1,c)) for c in range(6))==HEADERS and self.cells[0].get((0,0)), 'OA 主表提醒行或表头不符')
        main=self.sheets[0]
        merged=[]
        for _,k,b in main:
            if k==0xE5:
                merged += [struct.unpack_from('<HHHH',b,2+8*i) for i in range(u16(b))]
        need((0,0,0,5) in merged,'OA 主表 A1:F1 合并区域缺失')
        names=[]
        for _,k,b in self.global_records:
            if k==0x18 and len(b)>=15:
                n=b[3]; flag=b[14]&1
                names.append(b[15:15+n*(2 if flag else 1)].decode('utf-16-le' if flag else 'latin1'))
        need(all(n in names for n in NAMES),'OA 字典定义名称缺失')
        self.validation = {}
        for _,k,b in main:
            if k!=0x1BE: continue
            # DV list validation: in supplied template, reference to one defined name and explicit range list.
            need((u32(b)&0xF)==3 and len(b)>=35, '不支持的 OA 下拉验证结构')
            found=[]
            for count in range(1, min(1024,(len(b)-2)//8)+1):
                off=len(b)-2-count*8
                if u16(b,off)!=count: continue
                ranges=[struct.unpack_from('<HHHH',b,off+2+i*8) for i in range(count)]
                if all(r1<=r2 and c1==c2 and c1 in (0,2,4) for r1,r2,c1,c2 in ranges) and len({r[2] for r in ranges})==1 and any(r[0]<=2<=r[1] for r in ranges):
                    found.append((off,ranges))
            need(len(found)==1,'无法识别 OA 下拉验证范围')
            off,ranges=found[0]; col=ranges[0][2]
            need(col not in self.validation and any(r[0]<=2<=r[1] for r in ranges),'OA 下拉验证范围异常')
            self.validation[col]=(b,off,ranges)
        need(set(self.validation)=={0,2,4},'OA A/C/E 下拉验证不完整')
        self.dicts={field:{v for (r,c),v in self.cells[i].items() if c==0 and v} for field,i in [('category',1),('subtype',2),('language',3)]}

    def write(self, rows, output):
        for row in rows:
            for key,allowed in self.dicts.items():
                if row.get(key): need(row[key] in allowed, f'模板字典中没有 {key} 值 {row[key]}')
        # Preserve shared-string rich formatting for every surviving cell, remove old detail strings.
        strings=[]; ids={}; total=0
        def register(item):
            nonlocal total
            total+=1
            if item not in ids: ids[item]=len(strings); strings.append(item)
            return ids[item]
        def remap(b):
            return b[:6]+struct.pack('<I',register(self.strings[u32(b,6)]))
        main=self.sheets[0]
        # Main template is a single rectangular text-only A:F table. Reject unsupported cell records.
        cell_records={}; row_records={}
        for _,k,b in main:
            if k==0x208: row_records[u16(b)]=b
            elif k in CELL_TYPES:
                need(k in (0xFD,0x201), '跨平台入口仅支持主表为文本/空单元格的 OA 模板')
                r,c=struct.unpack_from('<HH',b)
                need(c<6, '主表 A:F 以外存在单元格，不支持此模板')
                cell_records[r,c]=(k,b)
        need(all(r in row_records for r in (0,1,2)),'模板缺少标准数据行格式')
        old_last=max(row_records)+1; last=max(old_last,len(rows)+2)
        default_style=[u16(cell_records.get((2,c),(None,b'\0'*4+struct.pack('<H',15)))[1],4) for c in range(6)]
        blocks=[]
        for begin in range(0,last,32):
            end=min(last,begin+32)
            rr=[]; cc=[]
            for r in range(begin,end):
                rb=bytearray(row_records.get(r,row_records[2])); struct.pack_into('<H',rb,0,r)
                rr.append(rec(0x208,rb)); row_bytes=[]
                for c in range(6):
                    old=cell_records.get((r,c))
                    if r<2:
                        if old:
                            k,b=old; row_bytes.append(rec(k,remap(b) if k==0xFD else b))
                    else:
                        xf=u16(old[1],4) if old else default_style[c]
                        prefix=struct.pack('<HHH',r,c,xf)
                        value=rows[r-2].get(FIELDS[c],'') if r-2<len(rows) else ''
                        if value:
                            idx=register((value.encode('utf-16-le'),b'',b''))
                            row_bytes.append(rec(0xFD,prefix+struct.pack('<I',idx)))
                        else:
                            row_bytes.append(rec(0x201,prefix))
                cc.append(b''.join(row_bytes))
            rbytes=b''.join(rr); cbytes=b''.join(cc)
            first=len(rbytes)-len(rr[0]); offsets=[first]+[len(c) for c in cc[:-1]]
            db=rec(0xD7,struct.pack('<I',len(rbytes)+len(cbytes))+struct.pack('<'+'H'*len(offsets),*offsets))
            blocks.append((rbytes+cbytes+db,len(rbytes)+len(cbytes)))
        # Other worksheets remain semantically unchanged. Only SST indexes / absolute DBCell offsets move.
        others=[]
        for sheet in self.sheets[1:]:
            others.append([(o,k,remap(b) if k==0xFD else b) for o,k,b in sheet])
        # Global records with BOUNDSHEET placeholders. SST size determines sheet offsets.
        gs=self.global_records; glob_parts=[]; bound_positions=[]; at=0
        i=0
        while i<len(gs):
            o,k,b=gs[i]
            if i==self.sst_start:
                chunk=sst_records(strings,total,at); i=self.sst_end
            else:
                if k==0x85: bound_positions.append(at+4)
                chunk=rec(k,b); i+=1
            glob_parts.append(chunk); at+=len(chunk)
        glob=bytearray(b''.join(glob_parts))
        main_start=len(glob)
        # Replace INDEX, DIMENSIONS, row/cell table and DBCELL records; preserve remaining sheet records.
        prefix=[]; suffix=[]; in_table=False; ended=False; index_at=None
        for _,k,b in main:
            if k in CELL_TYPES or k in (0x208,0xD7):
                need(not ended,'主表单元格记录非连续，不支持此模板'); in_table=True; continue
            if in_table: ended=True
            if k==0x20B:
                need(not in_table and len(b)>=16,'主表 INDEX 异常')
                index_at=sum(map(len,prefix))
                prefix.append(rec(k,b[:4]+struct.pack('<II',0,last)+b[12:16]+b'\0'*(4*len(blocks))))
                continue
            if k==0x200: b=struct.pack('<IIHHH',0,last,0,6,0)
            if k==0x1BE:
                col=next((c for c,(v,_,_) in self.validation.items() if v==b),None)
                need(col is not None,'无法识别下拉验证列')
                _,off,ranges=self.validation[col]
                if len(rows)+2>max(r[1] for r in ranges)+1:
                    ranges=[*ranges,(max(r[1] for r in ranges)+1,len(rows)+1,col,col)]
                    b=b[:off]+struct.pack('<H',len(ranges))+b''.join(struct.pack('<HHHH',*r) for r in ranges)
            (suffix if in_table else prefix).append(rec(k,b))
        need(index_at is not None and in_table,'主表缺少 INDEX 或单元格表')
        p=bytearray(b''.join(prefix)); offset=main_start+len(p); db_offsets=[]
        for b,db_rel in blocks:
            db_offsets.append(offset+db_rel); offset+=len(b)
        for i,pos in enumerate(db_offsets): put32(p,index_at+4+16+4*i,pos)
        main_bytes=bytes(p)+b''.join(b for b,_ in blocks)+b''.join(suffix)
        sheet_bytes=[main_bytes]; pos=main_start+len(main_bytes)
        for sheet in others:
            delta=pos-sheet[0][0]; parts=[]
            for _,k,b in sheet:
                if k==0x20B:
                    b=bytearray(b)
                    for j in range(16,len(b),4): put32(b,j,u32(b,j)+delta)
                parts.append(rec(k,b))
            data=b''.join(parts); sheet_bytes.append(data); pos+=len(data)
        pos=main_start
        for at,data in zip(bound_positions,sheet_bytes): put32(glob,at,pos); pos+=len(data)
        Path(output).write_bytes(self.ole.replace(bytes(glob)+b''.join(sheet_bytes)))

    def verify(self, output, rows):
        actual=Workbook(Path(output).read_bytes())
        need(actual.names==self.names and actual.visibility==self.visibility,'工作表结构回读不一致')
        need(actual.cells[1:]==self.cells[1:], '隐藏字典或样例工作表回读不一致')
        need(actual.cells[0].get((0,0))==self.cells[0].get((0,0)), '提醒行回读不一致')
        # Non-cell metadata, defined names, merges, validation formulas and base ranges must survive.
        def glob_signature(book):
            return [(k,b) for _,k,b in book.global_records if k in (0x18,0xE0,0x31,0x41E)]
        need(glob_signature(self)==glob_signature(actual),'名称、样式或格式回读不一致')
        def merge_sig(book): return [b for _,k,b in book.sheets[0] if k==0xE5]
        need(merge_sig(self)==merge_sig(actual),'合并区域回读不一致')
        for col,(b,off,ranges) in self.validation.items():
            other,off2,ranges2=actual.validation[col]
            need(b[:off]==other[:off2] and ranges2[:len(ranges)]==ranges,'下拉验证回读不一致')
            if rows: need(max(r[1] for r in ranges2)>=len(rows)+1,'下拉验证未覆盖全部数据行')
        expected={(i+2,j):row.get(f,'') for i,row in enumerate(rows) for j,f in enumerate(FIELDS) if row.get(f,'')}
        got={key:v for key,v in actual.cells[0].items() if key[0]>=2 and v}
        need(got==expected,'主表明细逐单元格回读不一致')
        # Verify sheet INDEX/DBCELL references and row-block coverage in actual file.
        for sheet in actual.sheets:
            indexes=[b for _,k,b in sheet if k==0x20B]; db=[o for o,k,_ in sheet if k==0xD7]
            need(len(indexes)==1 and [u32(indexes[0],j) for j in range(16,len(indexes[0]),4)]==db,'INDEX/DBCELL 回读不一致')


def write_xls(template, output, rows):
    book=Workbook(Path(template).read_bytes())
    book.write(rows,output)
    book.verify(output,rows)
