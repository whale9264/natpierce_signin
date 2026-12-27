' ============================================================
'  皎月连自动签到 —— 静默启动器
'  双击本文件，或让计划任务/自动任务程序调用本文件即可。
'  全程无任何窗口，运行完自动退出，不影响前台（如打游戏）。
'  运行结果记录在  signin.log  中。
'
'  使用前提：
'   1. 本机已安装 Python，且 pythonw.exe 在系统 PATH 中
'      （或在下方 pythonw 处填写你自己的 pythonw.exe 完整路径）；
'   2. 先运行一次图形界面版，填好账号密码并勾选「记住账号密码」，
'      让 config.json 生成在本目录；也可自行设置环境变量
'      NATPIERCE_USERNAME / NATPIERCE_PASSWORD。
' ============================================================
Option Explicit

Dim fso, ws, scriptDir, pyScript, pythonw, cmd

Set fso = CreateObject("Scripting.FileSystemObject")
Set ws = CreateObject("WScript.Shell")

' 脚本目录：本 .vbs 与 natpierce_signin.py 放在同一目录
scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
pyScript = scriptDir & "\natpierce_signin.py"

' pythonw.exe（无窗口版 Python）：优先用系统 PATH；找不到时请改成你的完整路径
pythonw = "pythonw.exe"

cmd = Chr(34) & pythonw & Chr(34) & " " & Chr(34) & pyScript & Chr(34)

' 0 = 隐藏窗口；True = 等待脚本运行结束（结束后本启动器也退出）
ws.Run cmd, 0, True
