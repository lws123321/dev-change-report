#requires -Version 5.1
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$InputFile,
    [string]$Repo = '.',
    [string]$OutDir,
    [ValidateSet('Both','Html','Xls')][string]$Only = 'Both',
    [switch]$CodeText,
    [string]$Template = (Join-Path $PSScriptRoot '导入模板_明细表.xls')
)
$ErrorActionPreference = 'Stop'

function Require-Text($value, $field) {
    if ($value -isnot [string] -or [string]::IsNullOrWhiteSpace($value)) { throw "$field 需要非空文本" }
    return $value
}

function Confirm-Rows($rows) {
    if ($rows -isnot [array]) { throw 'files 应为数组。没有代码明细时填 []。' }
    if ($rows.Count -gt 65534) { throw '超过 XLS 行数上限，请分批。' }
    $seen = [Collections.Generic.HashSet[string]]::new([StringComparer]::Ordinal)
    foreach ($r in $rows) {
        foreach ($field in @('category','subtype','path','remark')) { $null = Require-Text $r.$field $field }
        foreach ($field in @('category','subtype','path','module','language','remark')) {
            $v = $r.$field
            if ($null -ne $v -and ($v -isnot [string] -or $v.Length -gt 32767 -or $v.Trim() -cne $v -or $v -match '[\x00-\x1f]')) {
                throw "明细字段 $field 含非法值"
            }
        }
        if ($r.remark.Length -gt 40) { throw "备注超过40字：$($r.path)" }
        $r.path = $r.path.Replace('\','/')
        if ($r.path -match '^/|^[A-Za-z]:|(^|/)\.\.?(/|$)|/$|//') { throw "需要规范的相对文件路径：$($r.path)" }
        if (!$seen.Add($r.path)) { throw "文件路径重复：$($r.path)" }
    }
}

function New-CodeImage($caption, [string[]]$lines) {
    Add-Type -AssemblyName System.Drawing
    $resources = [Collections.Generic.List[IDisposable]]::new()
    try {
        $font = [Drawing.Font]::new('Microsoft YaHei', 12)
        $resources.Add($font)
        $mono = [Drawing.Font]::new('Consolas', 12)
        $resources.Add($mono)
        $probe = [Drawing.Bitmap]::new(1,1)
        $resources.Add($probe)
        $measure = [Drawing.Graphics]::FromImage($probe)
        $resources.Add($measure)
        $width = 1050
        $captionHeight = [int][Math]::Ceiling($measure.MeasureString($caption,$font,$width-32).Height)+10
        $heights = foreach ($line in $lines) {
            [int][Math]::Ceiling($measure.MeasureString($line,$mono,$width-32).Height)+3
        }
        $height = [int]($captionHeight + 32 + ($heights | Measure-Object -Sum).Sum)
        if ($height -gt 12000) { throw '片段过长，请选择更短的核心片段后重试' }
        $image = [Drawing.Bitmap]::new($width,$height)
        $resources.Add($image)
        $g = [Drawing.Graphics]::FromImage($image)
        $resources.Add($g)
        $g.Clear([Drawing.Color]::WhiteSmoke)
        $g.TextRenderingHint = [Drawing.Text.TextRenderingHint]::AntiAliasGridFit
        $g.DrawString($caption,$font,[Drawing.Brushes]::DarkSlateGray,[Drawing.RectangleF]::new(16,8,$width-32,$captionHeight))
        $y = $captionHeight+12
        for ($i=0; $i -lt $lines.Length; $i++) {
            $g.DrawString($lines[$i],$mono,[Drawing.Brushes]::MidnightBlue,[Drawing.RectangleF]::new(16,$y,$width-32,$heights[$i]))
            $y += $heights[$i]
        }
        $stream = [IO.MemoryStream]::new()
        $resources.Add($stream)
        $image.Save($stream,[Drawing.Imaging.ImageFormat]::Png)
        return [Convert]::ToBase64String($stream.ToArray())
    } finally {
        for ($i=$resources.Count-1; $i -ge 0; $i--) { $resources[$i].Dispose() }
    }
}

$layout = @'
<xsl:stylesheet version="1.0" xmlns:xsl="http://www.w3.org/1999/XSL/Transform">
<xsl:output method="html" encoding="utf-8" omit-xml-declaration="yes" indent="yes"/>
<xsl:template match="/report">
<div style="color:#243541;font-family:'Microsoft YaHei',Arial,sans-serif;font-size:14px;line-height:1.75;">
<h2 style="color:#193f58;font-size:21px;margin:0 0 10px;padding-bottom:6px;border-bottom:2px solid #28758b;"><xsl:value-of select="title"/></h2>
<xsl:if test="summary"><p style="margin:6px 0 14px;white-space:pre-wrap;"><xsl:value-of select="summary"/></p></xsl:if>
<xsl:if test="metadata/row"><table cellpadding="6" cellspacing="0" style="border-collapse:collapse;margin-bottom:14px;"><tbody><xsl:for-each select="metadata/row"><tr>
<th align="left" style="background:#eaf2f5;border:1px solid #b8cbd3;padding:5px 10px;"><xsl:value-of select="label"/></th>
<td style="border:1px solid #b8cbd3;padding:5px 10px;"><xsl:value-of select="value"/></td>
</tr></xsl:for-each></tbody></table></xsl:if>
<xsl:for-each select="section">
<h3 style="font-size:17px;color:#214c61;margin:18px 0 8px;padding:4px 9px;border-left:4px solid #28758b;background:#edf5f7;"><xsl:value-of select="heading"/></h3>
<xsl:for-each select="paragraph"><p style="margin:5px 0 9px;white-space:pre-wrap;"><xsl:value-of select="."/></p></xsl:for-each>
<xsl:if test="comparison/row">
<table cellpadding="6" cellspacing="0" style="border-collapse:collapse;margin:9px 0;width:100%;"><thead><tr>
<xsl:for-each select="comparison/header"><th align="left" style="color:#244c5a;background:#e8f1f4;border:1px solid #bbccd3;padding:6px 9px;"><xsl:value-of select="."/></th></xsl:for-each>
</tr></thead><tbody><xsl:for-each select="comparison/row"><tr><xsl:for-each select="cell"><td style="border:1px solid #bbccd3;padding:6px 9px;vertical-align:top;"><xsl:value-of select="."/></td></xsl:for-each></tr></xsl:for-each></tbody></table>
</xsl:if>
<xsl:for-each select="figure">
<xsl:if test="caption"><p style="margin:9px 0 4px;color:#456679;font-size:13px;"><strong><xsl:value-of select="caption"/></strong></p></xsl:if>
<xsl:choose><xsl:when test="image"><p style="margin:0 0 10px;"><img src="{image}" alt="{caption}" width="{@width}" style="max-width:100%;height:auto;border:1px solid #d2dce1;"/></p></xsl:when>
<xsl:otherwise><pre style="margin:4px 0;padding:10px;white-space:pre-wrap;background:#f3f6f7;"><xsl:value-of select="code"/></pre></xsl:otherwise></xsl:choose>
</xsl:for-each>
<xsl:if test="result"><p style="margin:9px 0 12px;padding:6px 10px;background:#edf6f0;border-left:3px solid #739783;"><strong>改后效果　</strong><xsl:value-of select="result"/></p></xsl:if>
</xsl:for-each>
</div></xsl:template></xsl:stylesheet>
'@

function Add-Node($parent, [string]$tag, [string]$text) {
    $node = $parent.OwnerDocument.CreateElement($tag)
    if ($text) { $node.InnerText = $text }
    $null = $parent.AppendChild($node)
    return ,$node
}

function Local-Asset($name,$root) {
    $name = Require-Text $name 'file'
    if ([IO.Path]::IsPathRooted($name)) { throw "需要相对路径：$name" }
    $path = [IO.Path]::GetFullPath([IO.Path]::Combine($root,$name))
    $prefix = $root.TrimEnd('\','/') + [IO.Path]::DirectorySeparatorChar
    if (!$path.StartsWith($prefix,[StringComparison]::OrdinalIgnoreCase)) { throw "路径超出读取目录：$name" }
    return $path
}

function Add-Image($figure,$mime,$data,[int]$width) {
    $figure.SetAttribute('width',[string]([Math]::Min(900,$width)))
    $null = Add-Node $figure 'image' ('data:'+$mime+';base64,'+$data)
}

function Add-Figure($sectionNode,$caption) {
    $f = Add-Node $sectionNode 'figure'
    $null = Add-Node $f 'caption' (Require-Text $caption '图注')
    return ,$f
}

function Write-ReportHtml($model,$root,$target) {
    $xml = [Xml.XmlDocument]::new()
    $report = $xml.CreateElement('report')
    $null = $xml.AppendChild($report)
    $null = Add-Node $report 'title' (Require-Text $model.title 'title')
    if ($model.summary) { $null = Add-Node $report 'summary' $model.summary }
    if ($model.metadata) {
        $meta = Add-Node $report 'metadata'
        foreach ($entry in $model.metadata) {
            $row = Add-Node $meta 'row'
            $null = Add-Node $row 'label' (Require-Text $entry.label 'metadata.label')
            $null = Add-Node $row 'value' (Require-Text $entry.value 'metadata.value')
        }
    }
    if ($model.sections -isnot [array] -or $model.sections.Count -lt 1) { throw 'sections 至少需要一个业务点' }
    foreach ($section in $model.sections) {
        $block = Add-Node $report 'section'
        $null = Add-Node $block 'heading' (Require-Text $section.heading 'heading')
        if ($section.paragraphs -isnot [array] -or $section.paragraphs.Count -lt 1) { throw 'paragraphs 至少需要一段' }
        foreach ($p in $section.paragraphs) { $null = Add-Node $block 'paragraph' (Require-Text $p 'paragraphs') }
        if ($section.table) {
            $t = Add-Node $block 'comparison'
            $cols = $section.table.headers
            if ($cols -isnot [array] -or $cols.Count -lt 1 -or !$section.table.rows) { throw 'table 需要 headers 和 rows' }
            foreach ($col in $cols) { $null = Add-Node $t 'header' (Require-Text $col 'table.headers') }
            foreach ($values in $section.table.rows) {
                if ($values -isnot [array] -or $values.Count -ne $cols.Count) { throw '表格数据行与表头列数不符' }
                $row = Add-Node $t 'row'
                foreach ($value in $values) { $null = Add-Node $row 'cell' ([string]$value) }
            }
        }
        foreach ($sample in $section.snippets) {
            $path = Local-Asset $sample.file $root
            $source = [IO.File]::ReadAllLines($path,[Text.Encoding]::UTF8)
            if ($sample.start -notmatch '^\d+$' -or $sample.end -notmatch '^\d+$') { throw "代码行号须为整数：$path" }
            $first = [int]$sample.start
            $last = [int]$sample.end
            if ($first -lt 1 -or $last -lt $first -or $last -gt $source.Length) { throw "代码行号越界：$path" }
            $lines = @(for ($n=$first; $n -le $last; $n++) { '{0,4}  {1}' -f $n,$source[$n-1].Replace("`t",'    ') })
            $label = "$($sample.file)  第 $first 至 $last 行"
            $caption = $label
            if ($sample.caption) { $caption = "$($sample.caption)（$label）" }
            $f = Add-Figure $block $caption
            if ($CodeText) { $null = Add-Node $f 'code' ($lines -join "`n") }
            else { Add-Image $f 'image/png' (New-CodeImage $label $lines) 900 }
        }
        foreach ($pic in $section.images) {
            $f = Add-Figure $block $pic.caption
            if ($pic.oaUrl) {
                $uri = [uri]$pic.oaUrl
                if (!$uri.IsAbsoluteUri -or $uri.Scheme -notin @('http','https')) { throw 'OA 图片地址须为 HTTP(S) 地址' }
                $f.SetAttribute('width','900')
                $null = Add-Node $f 'image' $uri.AbsoluteUri
            } else {
                $path = Local-Asset $pic.file $root
                $bytes = [IO.File]::ReadAllBytes($path)
                Add-Type -AssemblyName System.Drawing
                $stream = [IO.MemoryStream]::new($bytes)
                try {
                    $img = [Drawing.Image]::FromStream($stream)
                    try {
                        if ($img.RawFormat.Guid -eq [Drawing.Imaging.ImageFormat]::Png.Guid) { $mime = 'image/png' }
                        elseif ($img.RawFormat.Guid -eq [Drawing.Imaging.ImageFormat]::Jpeg.Guid) { $mime = 'image/jpeg' }
                        else { throw '实际截图须为 PNG 或 JPEG' }
                        Add-Image $f $mime ([Convert]::ToBase64String($bytes)) $img.Width
                    } finally { $img.Dispose() }
                } finally { $stream.Dispose() }
            }
        }
        foreach ($excerpt in $section.excerpts) {
            $caption = Require-Text $excerpt.caption 'excerpts.caption'
            if ($excerpt.lines -isnot [array] -or !$excerpt.lines.Count) { throw 'excerpts.lines 需要实际交付或确认的片段' }
            $f = Add-Figure $block $caption
            if ($CodeText) { $null = Add-Node $f 'code' ($excerpt.lines -join "`n") }
            else { Add-Image $f 'image/png' (New-CodeImage $caption ([string[]]$excerpt.lines)) 900 }
        }
        if ($section.result) { $null = Add-Node $block 'result' $section.result }
    }
    $imageCount = $xml.SelectNodes('/report/section/figure/image').Count
    if (!$CodeText -and $imageCount -eq 0) { throw '正文缺少图片。补入真实代码行、现有截图、最终提示词或已确认的规则摘录后重新生成。' }
    $xslt = [Xml.Xsl.XslCompiledTransform]::new()
    $styleReader = [Xml.XmlReader]::Create([IO.StringReader]::new($layout))
    try { $xslt.Load($styleReader) } finally { $styleReader.Dispose() }
    $settings = $xslt.OutputSettings.Clone()
    $settings.Encoding = [Text.UTF8Encoding]::new($false)
    $writer = [Xml.XmlWriter]::Create($target,$settings)
    try { $xslt.Transform($xml,$null,$writer) } finally { $writer.Dispose() }
    Write-Host "已生成 OA 正文源码，包含 $imageCount 张图。"
}

function Write-ReportXls($rows,$Template,$Output) {
    $fields = @('category','path','subtype','module','language','remark')
    $headers = @('类别(*)','明细内容(*)','小类(*)','模组','语言','备注')
    $main = '导入模板_明细表1'
    $excel = $null
    $book = $null
    function Get-Values($sheet, [int]$n) {
        return ,($sheet.Range("A1:F$n").Value2)
    }
    function Confirm-Layout($book, $sheet) {
        if ([int]$book.FileFormat -ne 56) { throw '模板应为 Excel 97–2003 格式' }
        if ($sheet.Range('A1').MergeArea.Columns.Count -ne 6) { throw '提醒行合并区域异常' }
        for ($col=1; $col -le 6; $col++) {
            if ($sheet.Cells.Item(2,$col).Value2 -cne $headers[$col-1]) { throw "模板第 $col 列表头不符" }
        }
        foreach ($col in @(1,3,5)) {
            if ($sheet.Cells.Item(3,$col).Validation.Type -ne 3) { throw "第 $col 列缺少列表验证" }
        }
    }
    function Get-Structure($book) {
        $result = @()
        foreach ($s in $book.Worksheets) { $result += "$($s.Name)|$($s.Visible)" }
        foreach ($name in @('hidden33486','hidden350d3','hidden442f9')) {
            $named = $book.Names.Item($name)
            $result += "$name=$($named.RefersTo)"
            foreach ($cell in $named.RefersToRange.Cells) { $result += [string]$cell.Value2 }
        }
        return ($result -join "`n")
    }
    try {
        foreach ($id in @('Excel.Application','ket.Application')) {
            try { $excel = New-Object -ComObject $id; break } catch { continue }
        }
        if ($null -eq $excel) { throw '未找到支持 COM 的桌面 Excel 或 WPS 表格' }
        $excel.DisplayAlerts = $false
        if (Test-Path -LiteralPath $Output) { throw '临时输出路径已存在' }
        Copy-Item -LiteralPath $Template -Destination $Output
        $book = $excel.Workbooks.Open($Output, 0, $false)
        if ($book.ReadOnly) { throw '模板副本为只读' }
        $sheet = $book.Worksheets.Item($main)
        Confirm-Layout $book $sheet
        $layout = Get-Structure $book
        $note = $sheet.Range('A1').Value2
        $dicts = @{}
        foreach ($pair in @(@('category','hidden33486'),@('subtype','hidden350d3'),@('language','hidden442f9'))) {
            $dicts[$pair[0]] = @($book.Names.Item($pair[1]).RefersToRange.Cells | ForEach-Object { [string]$_.Value2 })
        }
        $used = $sheet.UsedRange
        $last = [Math]::Max(3, $used.Row + $used.Rows.Count - 1)
        $null = $sheet.Range("A3:F$last").ClearContents()
        for ($i=0; $i -lt $rows.Count; $i++) {
            $item = $rows[$i]
            foreach ($key in $dicts.Keys) {
                if ($item.$key -and ($dicts[$key] -cnotcontains $item.$key)) { throw "模板字典中没有 $key 值 $($item.$key)" }
            }
            for ($j=0; $j -lt $fields.Count; $j++) {
                $value = [string]$item.($fields[$j])
                if ($value) {
                    $cell = $sheet.Cells.Item([int]($i+3),[int]($j+1))
                    $cell.NumberFormat = '@'
                    $cell.Value2 = $value
                }
            }
        }
        if ($rows.Count + 2 -gt 32768) {
            foreach ($letter in @('A','C','E')) {
                $formula = $sheet.Range("${letter}3").Validation.Formula1
                $rule = $sheet.Range("${letter}32769:${letter}$($rows.Count + 2)").Validation
                $rule.Delete()
                $rule.Add(3,1,1,$formula)
            }
        }
        $book.Save()
        $book.Close($false)
        $book = $null
        $book = $excel.Workbooks.Open($Output, 0, $true)
        $sheet = $book.Worksheets.Item($main)
        Confirm-Layout $book $sheet
        if ($layout -cne (Get-Structure $book) -or $sheet.Range('A1').Value2 -cne $note) {
            throw '工作表、命名区域、字典或提醒行回读不一致'
        }
        $count = [Math]::Max($last, $rows.Count+2)
        $table = Get-Values $sheet $count
        for ($i=3; $i -le $count; $i++) {
            for ($j=1; $j -le 6; $j++) {
                $want = ''
                if ($i-3 -lt $rows.Count) {
                    $entry = $rows[$i-3]
                    $want = [string]$entry.($fields[$j-1])
                }
                if ([string]$table[$i,$j] -cne $want) { throw "主表第 $i 行第 $j 列回读不符" }
            }
        }
    } finally {
        if ($null -ne $book) { $book.Close($false) }
        if ($null -ne $excel) { $excel.Quit() }
    }
}

# Stage both outputs before publishing so a failed spreadsheet never produces a mixed pair.
$root = (Resolve-Path -LiteralPath $Repo).ProviderPath
$inputPath = (Resolve-Path -LiteralPath $InputFile).ProviderPath
$model = [IO.File]::ReadAllText($inputPath,[Text.Encoding]::UTF8) | ConvertFrom-Json
if (!$PSBoundParameters.ContainsKey('OutDir')) {
    $runId = (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [Guid]::NewGuid().ToString('N').Substring(0,8)
    $OutDir = Join-Path './change-report' $runId
}
$dir = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutDir)
Write-Host "[dev-change-report/windows-v3] $PSCommandPath"
Write-Host "本轮输出目录：$dir"
$null = [IO.Directory]::CreateDirectory($dir)
if ($Only -ne 'Html') {
    $templatePath = (Resolve-Path -LiteralPath $Template).ProviderPath
    if ([string]::Equals($templatePath,(Join-Path $dir 'report.xls'),[StringComparison]::OrdinalIgnoreCase)) { throw '输出路径与模板相同。' }
    Confirm-Rows $model.files
}
$stage = Join-Path $dir ('.oa-'+[Guid]::NewGuid().ToString('N'))
$null = [IO.Directory]::CreateDirectory($stage)
$sha = [Security.Cryptography.SHA256]::Create()
try { $key = [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($dir.ToUpperInvariant()))).Replace('-','') } finally { $sha.Dispose() }
$mutex = [Threading.Mutex]::new($false,('Local\dev-change-report-'+$key))
$owned = $false
try {
    try { $owned = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $owned = $true }
    if (!$owned) { throw '同一目录中另一份报告正在生成。' }
    $names = [Collections.Generic.List[string]]::new()
    if ($Only -ne 'Xls') {
        Write-ReportHtml $model $root (Join-Path $stage 'report.html')
        $names.Add('report.html')
    }
    if ($Only -ne 'Html') {
        Write-ReportXls $model.files $templatePath (Join-Path $stage 'report.xls')
        $names.Insert(0,'report.xls')
    }
    $published = @()
    try {
        foreach ($name in $names) {
            $old = Join-Path $dir $name
            $new = Join-Path $stage $name
            if ([IO.File]::Exists($old)) {
                [IO.File]::Replace($new,$old,(Join-Path $stage ('old-'+$name)))
            } else { [IO.File]::Move($new,$old) }
            $published += $name
        }
    } catch {
        foreach ($name in $published) {
            $backup = Join-Path $stage ('old-'+$name)
            $dest = Join-Path $dir $name
            if ([IO.File]::Exists($backup)) { [IO.File]::Copy($backup,$dest,$true) } else { [IO.File]::Delete($dest) }
        }
        throw
    }
    foreach ($name in $names) { Write-Output (Join-Path $dir $name) }
    if ($Only -ne 'Html') { Write-Output "已回读 $($model.files.Count) 条文件明细。" }
} finally {
    if ($owned) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
    if ([IO.Directory]::Exists($stage)) { [IO.Directory]::Delete($stage,$true) }
}
