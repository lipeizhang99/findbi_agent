import json
from http.cookiejar import CookieJar
from typing import Any, Dict, List, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, ProxyHandler, Request, build_opener


class RsbiClient:
    def __init__(self, base_url: str, username: str = "", password: str = "", timeout: float = 15) -> None:
        self.base_url = base_url.rstrip("/")
        self.username = username
        self.password = password
        self.timeout = timeout
        self.cookie_jar = CookieJar()
        self.opener = build_opener(ProxyHandler({}), HTTPCookieProcessor(self.cookie_jar))
        self.is_logged_in = False

    def get(self, path: str, params: Optional[Dict[str, Any]] = None) -> Any:
        url = f"{self.base_url}{path}"
        clean_params = {k: v for k, v in (params or {}).items() if v is not None}
        if clean_params:
            url = f"{url}?{urlencode(clean_params)}"
        return self._request("GET", url, require_auth=True)

    def post_form(self, path: str, data: Optional[Dict[str, Any]] = None, require_auth: bool = True) -> Any:
        body = urlencode(data or {}).encode("utf-8")
        headers = {"Content-Type": "application/x-www-form-urlencoded; charset=utf-8"}
        return self._request("POST", f"{self.base_url}{path}", body=body, headers=headers, require_auth=require_auth)

    def post_json(self, path: str, payload: Dict[str, Any]) -> Any:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json; charset=utf-8"}
        return self._request("POST", f"{self.base_url}{path}", body=body, headers=headers, require_auth=True)

    def login(self) -> None:
        if not self.username or not self.password:
            raise RuntimeError("rsbi-os 需要登录，请设置环境变量 RSBI_USERNAME 和 RSBI_PASSWORD")

        result = self.post_form(
            "/doLogin.action",
            {"userName": self.username, "password": self.password},
            require_auth=False,
        )
        if isinstance(result, dict) and result.get("result") == 1:
            self.is_logged_in = True
            return

        msg = result.get("msg") if isinstance(result, dict) else result
        raise RuntimeError(f"rsbi-os 登录失败：{msg}")

    def list_datasets(self) -> Any:
        return self.get("/model/listDataset.action")

    def get_dataset_config(self, dataset_id: str) -> Any:
        return self.get("/model/getDatasetCfg.action", {"dsetId": dataset_id})

    def query_dataset(self, dataset_id: str, datasource_id: Optional[str]) -> Any:
        return self.get("/model/queryDataset.action", {"dsetId": dataset_id, "dsid": datasource_id})

    def table_view(self, payload: Dict[str, Any]) -> Any:
        return self.post_json("/bireport/TableView.action", payload)

    def chart_view(self, payload: Dict[str, Any]) -> Any:
        return self.post_json("/bireport/ChartView.action", payload)

    def cookie_names(self) -> List[str]:
        return [cookie.name for cookie in self.cookie_jar]

    def _request(
        self,
        method: str,
        url: str,
        body: Optional[bytes] = None,
        headers: Optional[Dict[str, str]] = None,
        require_auth: bool = False,
        retry_on_no_login: bool = True,
    ) -> Any:
        if require_auth and not self.is_logged_in:
            self.login()

        request = Request(url=url, data=body, headers=headers or {}, method=method)
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                content = response.read().decode("utf-8")
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="ignore")
            raise RuntimeError(f"rsbi-os 接口返回异常：HTTP {exc.code} {detail}") from exc
        except URLError as exc:
            raise RuntimeError(f"无法连接 rsbi-os 后端：{exc.reason}") from exc
        except (ConnectionResetError, TimeoutError, OSError) as exc:
            raise RuntimeError(f"连接 rsbi-os 后端失败：{exc}") from exc

        if not content:
            return None

        try:
            result = json.loads(content)
        except json.JSONDecodeError:
            return content

        if require_auth and self._is_no_login(result) and retry_on_no_login:
            self.is_logged_in = False
            self.login()
            return self._request(method, url, body, headers, require_auth, retry_on_no_login=False)

        return result

    @staticmethod
    def _is_no_login(result: Any) -> bool:
        return isinstance(result, dict) and result.get("result") == 2
