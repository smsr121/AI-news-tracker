# 허브 페이지 커버 — 미니멀 다크.
#
#   powershell -File scripts/hub_cover.ps1 [출력경로]
#
# 의존성 없음: Windows 에 내장된 System.Drawing 으로 그린다 (PIL 불필요).
# 1500x600. Notion 은 커버를 세로로 잘라 보여주므로 내용은 중앙 40% 에 둔다.
# 색 램프(파랑→노랑→주황→빨강)는 점수 커버·막대 그래프와 같은 것이다 — 브랜드 표식.

param([string]$Out = "data/_hub_cover.png")

Add-Type -AssemblyName System.Drawing

$W = 1500; $H = 600
$bmp = New-Object System.Drawing.Bitmap $W, $H
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.SmoothingMode = 'AntiAlias'
$g.TextRenderingHint = 'AntiAliasGridFit'

# 바탕: Notion 다크 모드 페이지 배경(#191919)보다 살짝 어둡게 — 경계가 보이되 튀지 않게
$g.Clear([System.Drawing.Color]::FromArgb(0x14, 0x14, 0x14))

$padX = 120
$midY = [int]($H / 2)

# 제목
$titleFont = New-Object System.Drawing.Font("Segoe UI Light", 64, [System.Drawing.FontStyle]::Regular, [System.Drawing.GraphicsUnit]::Pixel)
$titleBrush = New-Object System.Drawing.SolidBrush ([System.Drawing.Color]::FromArgb(0xEC, 0xEC, 0xEC))
$g.DrawString("AI Issue Tracker", $titleFont, $titleBrush, $padX - 6, $midY - 92)

# 램프 선 — 제목 아래, 짧게. 점수 띠와 같은 색 순서.
$lineY = $midY + 4
$lineW = 220
$rect = New-Object System.Drawing.Rectangle $padX, $lineY, $lineW, 3
$ramp = New-Object System.Drawing.Drawing2D.LinearGradientBrush $rect, ([System.Drawing.Color]::FromArgb(0x4A,0x90,0xD9)), ([System.Drawing.Color]::FromArgb(0xE8,0x2C,0x1F)), 0
$blend = New-Object System.Drawing.Drawing2D.ColorBlend
$blend.Colors = @(
    [System.Drawing.Color]::FromArgb(0x4A,0x90,0xD9),
    [System.Drawing.Color]::FromArgb(0xF5,0xC2,0x42),
    [System.Drawing.Color]::FromArgb(0xF5,0x8A,0x1F),
    [System.Drawing.Color]::FromArgb(0xE8,0x2C,0x1F))
$blend.Positions = @(0.0, 0.45, 0.72, 1.0)
$ramp.InterpolationColors = $blend
$g.FillRectangle($ramp, $rect)

# 부제 — 회색, 작게
$subFont = New-Object System.Drawing.Font("Malgun Gothic", 20, [System.Drawing.FontStyle]::Regular, [System.Drawing.GraphicsUnit]::Pixel)
$subBrush = New-Object System.Drawing.SolidBrush ([System.Drawing.Color]::FromArgb(0x8A, 0x8A, 0x8A))
$g.DrawString("임계값을 넘은 사건만 발행한다.  조용한 주에는 0건이 정상이다.", $subFont, $subBrush, $padX - 2, $lineY + 22)

$dir = Split-Path -Parent $Out
if ($dir -and -not (Test-Path $dir)) { New-Item -ItemType Directory -Force $dir | Out-Null }
$bmp.Save((Join-Path (Get-Location) $Out), [System.Drawing.Imaging.ImageFormat]::Png)
$g.Dispose(); $bmp.Dispose()
Write-Output "saved $Out"
