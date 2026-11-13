import pytest

from lang3s.core.retries import retry, retry_async


def test_retry_no_args_success():
    calls = 0

    @retry
    def add(a: int, b: int) -> int:
        nonlocal calls
        calls += 1
        return a + b

    assert add(2, 3) == 5
    assert calls == 1
    assert add.__name__ == "add"


def test_retry_empty_parens_success():
    calls = 0

    @retry()
    def succeed():
        nonlocal calls
        calls += 1
        return "ok"

    assert succeed() == "ok"
    assert calls == 1


def test_retry_with_retries_eventual_success():
    calls = 0

    @retry(max_retries=3, delay_base=0)
    def fail_twice():
        nonlocal calls
        calls += 1
        if calls < 3:
            raise ValueError("temporary error")
        return "recovered"

    assert fail_twice() == "recovered"
    assert calls == 3


def test_retry_exceeds_max_retries():
    calls = 0

    @retry(max_retries=2, delay_base=0)
    def always_fail():
        nonlocal calls
        calls += 1
        raise KeyError("permanent error")

    with pytest.raises(KeyError, match="permanent error"):
        always_fail()

    assert calls == 3  # initial + 2 retries


def test_retry_no_retry_list():
    calls = 0

    @retry(no_retry=[ValueError], max_retries=3, delay_base=0)
    def fails_no_retry():
        nonlocal calls
        calls += 1
        raise ValueError("do not retry")

    with pytest.raises(ValueError, match="do not retry"):
        fails_no_retry()

    assert calls == 1


def test_retry_no_retry_single_type():
    calls = 0

    @retry(no_retry=ValueError, max_retries=3, delay_base=0)
    def fails_no_retry():
        nonlocal calls
        calls += 1
        raise ValueError("do not retry")

    with pytest.raises(ValueError, match="do not retry"):
        fails_no_retry()

    assert calls == 1


def test_retry_positional_no_retry():
    calls = 0

    @retry([ValueError], 3, 0)
    def fails_no_retry():
        nonlocal calls
        calls += 1
        raise ValueError("do not retry")

    with pytest.raises(ValueError, match="do not retry"):
        fails_no_retry()

    assert calls == 1


def test_retry_positional_single_exception():
    calls = 0

    @retry(ValueError, 3, 0)
    def fails_no_retry():
        nonlocal calls
        calls += 1
        raise ValueError("do not retry")

    with pytest.raises(ValueError, match="do not retry"):
        fails_no_retry()

    assert calls == 1


def test_retry_direct_call():
    calls = 0

    def raw_func(x: int) -> int:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("first try fail")
        return x * 2

    wrapped = retry(raw_func, max_retries=2, delay_base=0)
    assert wrapped(5) == 10
    assert calls == 2


def test_retry_on_async_function_raises_type_error():
    async def async_fn():
        return 1

    with pytest.raises(TypeError, match="coroutine function.*@retry_async"):
        retry(async_fn)


def test_retry_invalid_args():
    with pytest.raises(ValueError, match="max_retries must be >= 0"):
        retry(max_retries=-1)

    with pytest.raises(ValueError, match="delay_base must be >= 0"):
        retry(delay_base=-1)

    with pytest.raises(TypeError, match="Elements of no_retry must be Exception classes"):
        retry(no_retry=["not_an_exception"])  # type: ignore

    with pytest.raises(TypeError, match="no_retry must be an Exception class"):
        retry(no_retry=123)  # type: ignore


@pytest.mark.anyio
async def test_retry_async_no_args_success():
    calls = 0

    @retry_async
    async def add_async(a: int, b: int) -> int:
        nonlocal calls
        calls += 1
        return a + b

    assert await add_async(4, 5) == 9
    assert calls == 1


@pytest.mark.anyio
async def test_retry_async_with_retries():
    calls = 0

    @retry_async(max_retries=3, delay_base=0)
    async def fail_twice_async():
        nonlocal calls
        calls += 1
        if calls < 3:
            raise ValueError("async temporary error")
        return "async recovered"

    assert await fail_twice_async() == "async recovered"
    assert calls == 3


@pytest.mark.anyio
async def test_retry_async_no_retry():
    calls = 0

    @retry_async(no_retry=[ValueError], max_retries=3, delay_base=0)
    async def fails_no_retry_async():
        nonlocal calls
        calls += 1
        raise ValueError("do not retry async")

    with pytest.raises(ValueError, match="do not retry async"):
        await fails_no_retry_async()

    assert calls == 1


@pytest.mark.anyio
async def test_retry_async_direct_call():
    calls = 0

    async def raw_async(val: str) -> str:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("async fail 1")
        return val.upper()

    wrapped = retry_async(raw_async, max_retries=2, delay_base=0)
    assert await wrapped("hello") == "HELLO"
    assert calls == 2


def test_retry_uses_exponential_delays(monkeypatch):
    delays = []
    monkeypatch.setattr("lang3s.core.retries.time.sleep", delays.append)

    @retry(max_retries=2, delay_base=3)
    def fail():
        raise RuntimeError("permanent")

    with pytest.raises(RuntimeError, match="permanent"):
        fail()
    assert delays == [3, 9]


@pytest.mark.anyio
async def test_async_retry_single_exception_is_not_retried():
    calls = 0

    @retry_async(no_retry=ValueError, delay_base=0)
    async def fail():
        nonlocal calls
        calls += 1
        raise ValueError("excluded")

    with pytest.raises(ValueError, match="excluded"):
        await fail()
    assert calls == 1
