# 用 Python 看懂查询参数：留空会生成 `?kind=` 吗？

打开 [Bitpont 请求生成器](https://www.bitpont.com/developers/api-reference/?resource=hyperliquid.markets#api-explorer)，选择 **Read a resource**、`hyperliquid.markets` 和 **Python**。这个接口可以查询两类市场：现货（`spot`）和永续合约（`perp`）。如果把 `kind` 留在 **Not set**，服务器会收到一个空字符串吗？

先别运行网页给出的代码。把 `kind` 从 **Not set** 改成 **spot**，观察两次预览里的 `params` 和 `url`。两次的基础地址一样，变化藏在参数字典里。下面用 Python 3.10 或更高版本的标准库把它拆开。前四节都可以离线完成。

## 1. 先打印即将发出的地址

把这段代码保存为 `preview.py`，运行 `python preview.py`。下面几节的代码可以接在同一个文件里。

```python
from urllib.parse import parse_qs, urlencode, urlsplit

base = "https://www.bitpont.com/api/v1/read/hyperliquid.markets"

def preview(params):
    if params:
        return base + "?" + urlencode(params)
    return base

for params in ({}, {"kind": ""}, {"kind": "spot"}):
    print(preview(params))
```

输出的三行分别是：

```text
https://www.bitpont.com/api/v1/read/hyperliquid.markets
https://www.bitpont.com/api/v1/read/hyperliquid.markets?kind=
https://www.bitpont.com/api/v1/read/hyperliquid.markets?kind=spot
```

网页的两次预览对应第一行和第三行。第一行的字典里没有键，`if params` 的条件为假，函数直接返回基础地址。第二行的字典里有一个键，即使值是空字符串，条件也成立。`urlencode` 负责生成 `kind=`，问号由我们的函数添加。

第二行只用来观察编码结果。这个接口列出的有效选项是 `perp` 和 `spot`，不能据此推断服务端接受空字符串。

## 2. 为什么解析后又看不出区别了？

把第二行交给 `urlsplit`，取出问号后面的查询串，再用 `parse_qs` 把它还原成字典。

```python
query = urlsplit(preview({"kind": ""})).query
print(repr(query))                              # 'kind='
print(parse_qs(query))                          # {}
print(parse_qs(query, keep_blank_values=True))  # {'kind': ['']}
```

默认情况下，`parse_qs` 会丢弃空值。如果只看中间那行，容易把“明确传了空值”误判成“没传这个参数”。排查请求时，先保留原始查询串，再决定是否忽略空值。解析结果中的值是列表，因为同一个键可以出现多次。

## 3. 给下拉框写一个明确的规则

假设程序用 `None` 表示用户还没选。直接调用 `urlencode({"kind": None})` 会得到字符串 `kind=None`。我们可以在编码之前处理这个分支，同时拦住拼写错误。

```python
def market_params(kind):
    if kind is None:
        return {}
    if kind not in ("perp", "spot"):
        raise ValueError("kind must be perp or spot")
    return {"kind": kind}

assert preview(market_params(None)) == base
assert preview(market_params("spot")) == base + "?kind=spot"
assert preview(market_params("perp")) == base + "?kind=perp"
```

试着调用 `market_params("")`。程序应该在本地抛出 `ValueError`。这条规则只适用于当前字段。换成数量或页码时要重读接口约定，直接用 `if value` 过滤会连整数 `0` 一起丢掉。

## 4. 练习：值里有 `&` 会怎样？

假设另一个搜索框允许输入 `A&B + C`。先猜猜服务器会读到几个参数。下面只在本地做往返测试。

```python
text = "A&B + C"
query = urlencode({"q": text})
print(query)  # q=A%26B+%2B+C
assert parse_qs(query, keep_blank_values=True) == {"q": [text]}
```

原文中的 `&` 变成 `%26`，加号变成 `%2B`，空格变成 `+`。解析后仍然只有一个键。手动拼接 `"q=" + text` 会让原文中的 `&` 被当成参数分隔符。

## 5. 可选：核对服务端实际返回的市场

把 `preview.py` 放在仓库根目录，或使用已安装的 Bitpont Python 客户端。把下面的代码追加到文件末尾，再运行 `python preview.py`。这一步会发出两次公开的只读请求，无需密钥或钱包。遇到错误或数据不完整时就停止，遵守[访问限制](https://www.bitpont.com/developers/free-access/)。

```python
from bitpont import BitpontClient

client = BitpontClient()
for choice in (None, "spot"):
    params = market_params(choice)
    result = client.read("hyperliquid.markets", **params)
    if (result.state != "available" or result.freshness != "observed"
            or result.data.get("stale") is not False):
        print("Skip", result.state, result.freshness)
        break
    actual = result.data["kind"]
    if choice is not None and actual != choice:
        raise ValueError("Unexpected market kind")
    print(preview(params), actual)
```

`**params` 把字典展开成关键字参数。空字典对应 `client.read("hyperliquid.markets")`，第二次调用相当于传入 `kind="spot"`。客户端会完成编码，无需把查询串再拼进资源名。

这次实测中，[省略参数](https://www.bitpont.com/api/v1/read/hyperliquid.markets)返回的 `data.kind` 是 `perp`，[指定现货](https://www.bitpont.com/api/v1/read/hyperliquid.markets?kind=spot)返回的是 `spot`。第一条 URL 本身没有写入 `perp`。如果程序必须读取某一类市场，就显式传入该值并核对响应，避免依赖服务端当前的默认选择。

延伸阅读：[Python 标准库的查询字符串编码和解析](https://docs.python.org/zh-cn/3/library/urllib.parse.html#urllib.parse.urlencode)。
