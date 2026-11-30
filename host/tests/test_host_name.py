from cchud_daemon.codec import TAG_HOST_NAME, encode_work_frames
from cchud_daemon.host_identity import host_name


def test_host_name_from_env_trimmed_to_utf8_boundary(monkeypatch):
    monkeypatch.setenv("CCHUD_HOST_NAME", "  公司 笔记本电脑  ")
    assert host_name(0x481480CF) == "公司 笔"      # 截到 12 字节以内，不切断汉字


def test_host_name_defaults_to_host_id_prefix(monkeypatch):
    monkeypatch.delenv("CCHUD_HOST_NAME", raising=False)
    assert host_name(0x481480CF) == "Mac-4814"
    monkeypatch.setenv("CCHUD_HOST_NAME", "   ")
    assert host_name(0x0000ABCD) == "Mac-0000"


def tags(frame):
    out, i = {}, 4
    while i < len(frame):
        tag, n = frame[i:i + 2]; out[tag] = frame[i + 2:i + 2 + n]; i += n + 2
    return out


def test_every_work_frame_carries_host_name_and_fits_mtu():
    row = dict(key=1, client_id=0, state='tool', kind='none', phase='command', time_known=True,
               project='项目' * 40, model='m' * 40, effort='high' * 4, detail='Bash' * 10, step='步骤' * 40,
               session_title='标题' * 80, short_id='A' * 12, progress='进展' * 80)
    frames = encode_work_frames([row] * 8, 7, 0x481480CF, "公司MacBook")
    assert frames and all(len(f) <= 244 for f in frames)
    assert all(tags(f)[TAG_HOST_NAME].decode() == "公司MacBoo" for f in frames)
    assert TAG_HOST_NAME not in tags(encode_work_frames([row], 7, 1)[0])   # 未给名称时不带该 tag


def test_host_name_file_used_when_env_missing(tmp_path, monkeypatch):
    monkeypatch.delenv("CCHUD_HOST_NAME", raising=False)
    path = tmp_path / "host_name"
    assert host_name(0x481480CF, path) == "Mac-4814"        # 文件不存在
    path.write_text("家里\n")
    assert host_name(0x481480CF, path) == "家里"
    monkeypatch.setenv("CCHUD_HOST_NAME", "公司")
    assert host_name(0x481480CF, path) == "公司"            # 环境变量优先


def test_cli_name_sets_and_shows(tmp_path, monkeypatch, capsys):
    from cchud_daemon import cli
    monkeypatch.delenv("CCHUD_HOST_NAME", raising=False)
    monkeypatch.setattr(cli, "SOCK", str(tmp_path / "daemon.sock"))
    assert cli.main(["name", "公司", "笔记本电脑"]) == 0
    assert (tmp_path / "host_name").read_text() == "公司 笔\n"
    assert "已截为" in capsys.readouterr().out
    assert cli.main(["name"]) == 0 and capsys.readouterr().out.strip() == "公司 笔"
    assert cli.main(["name", "  "]) == 2
