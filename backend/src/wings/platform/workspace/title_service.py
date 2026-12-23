"""首轮工作会话（WorkThread）FAST 档后台异步标题提炼服务（ADR-0010）。"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wings.model_gateway import GatewayMessage, GatewayRequest, ModelTier
from wings.platform.agent_runtime.deps import WorkflowDependencies
from wings.platform.jobs import BackgroundJob, BackgroundJobQueue
from wings.platform.workspace.models import StaffThreadState, WorkThread
from wings.shared import PiiRedactor

logger = logging.getLogger(__name__)

JOB_TYPE_AUTO_TITLE = "workspace.auto_title"
_DEFAULT_TITLE_TIMEOUT_SECONDS = 15.0
_MAX_INPUT_CHARS = 500
_MAX_TITLE_CHARS = 20
_SAFE_TRIM_CHARS = 16
_FAKE_FALLBACK_SENTINEL = "deterministic-fake-response"

_TITLE_SYSTEM_PROMPT = (
    "你是内部灵活用工合规与工单工作空间的会话标题助手。"
    "请根据用户的首条消息，提炼一个 8 到 16 个汉字的凝练中文标题。"
    "要求：直接输出纯文本标题本身，不要包含引号、书名号、句号、换行、编号或多余解释；"
    "若消息包含脱敏占位符，请忽略占位符并保留核心业务主题。"
)

_PREFIX_RE = re.compile(r"^(?:标题|会话标题|主题|title)\s*[:：]\s*", flags=re.IGNORECASE)
_EDGE_QUOTES = "\"'“”‘’`「」『』《》【】"
_TRAILING_PUNCT = "。！？!?；;，,：:、."
_PLACEHOLDER_ONLY_RE = re.compile(r"^(?:\[[^\]]+\]|\s|[，,。、；;：:])+$")


def sanitize_generated_title(raw: str) -> str | None:
    """清洗模型生成的原始标题文本；无效或降级占位串返回 `None`。"""
    if not raw:
        return None
    first_line = next((line.strip() for line in raw.splitlines() if line.strip()), "")
    if not first_line:
        return None
    if first_line.lower() == _FAKE_FALLBACK_SENTINEL:
        return None

    cleaned = _PREFIX_RE.sub("", first_line).strip()
    cleaned = cleaned.strip(_EDGE_QUOTES).strip()
    cleaned = cleaned.rstrip(_TRAILING_PUNCT).strip()
    cleaned = cleaned.strip(_EDGE_QUOTES).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)

    if not cleaned or cleaned.lower() == _FAKE_FALLBACK_SENTINEL:
        return None
    if _PLACEHOLDER_ONLY_RE.fullmatch(cleaned):
        return None

    if len(cleaned) > _MAX_TITLE_CHARS:
        cleaned = cleaned[:_SAFE_TRIM_CHARS].rstrip(_TRAILING_PUNCT).strip()
    return cleaned or None


class ThreadTitleService:
    """管理工作会话（WorkThread）首轮 FAST 档后台异步标题提炼与任务生命周期。"""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        get_workflow_deps: Callable[[], WorkflowDependencies],
        job_queue: BackgroundJobQueue | None = None,
        timeout_seconds: float = _DEFAULT_TITLE_TIMEOUT_SECONDS,
    ) -> None:
        self._session_factory = session_factory
        self._get_workflow_deps = get_workflow_deps
        self._job_queue = job_queue
        self._timeout_seconds = timeout_seconds
        self._tasks: set[asyncio.Task[None]] = set()
        self._redactor = PiiRedactor()

    def register_handler(self, job_queue: BackgroundJobQueue) -> None:
        """向后台作业队列注册 `workspace.auto_title` 标准 Handler。"""
        job_queue.register_handler(JOB_TYPE_AUTO_TITLE, self.handle_job)

    async def handle_job(self, job: BackgroundJob) -> None:
        """消费 `workspace.auto_title` 持久化作业并安全回写未锁定标题。"""
        thread_id = str(job.payload.get("thread_id", "")).strip()
        owner_staff_id = str(job.payload.get("owner_staff_id", "")).strip()
        first_user_message = str(job.payload.get("first_user_message", "")).strip()
        if not thread_id or not owner_staff_id or not first_user_message:
            logger.debug("Auto-title job %s skipped due to incomplete payload", job.id)
            return
        await self._generate_and_persist(
            thread_id=thread_id,
            owner_staff_id=owner_staff_id,
            first_user_message=first_user_message,
        )

    async def enqueue_auto_title(
        self,
        *,
        thread_id: str,
        owner_staff_id: str,
        first_user_message: str,
    ) -> str | None:
        """脱敏首条消息并幂等入队至 `BackgroundJobQueue`，返回作业 ID。"""
        if self._job_queue is None:
            return None
        cleaned_input = first_user_message.strip()
        if not cleaned_input:
            return None
        # 入队前先脱敏，避免原始敏感信息落盘至平台作业表
        redacted = self._redactor.redact_text(cleaned_input).strip()
        if not redacted:
            return None
        return await self._job_queue.enqueue(
            JOB_TYPE_AUTO_TITLE,
            {
                "thread_id": thread_id,
                "owner_staff_id": owner_staff_id,
                "first_user_message": redacted[:_MAX_INPUT_CHARS],
            },
            idempotency_key=f"{JOB_TYPE_AUTO_TITLE}:{thread_id}",
            # 标题提炼显式 max_attempts=1，用于异常时静默回退占位标题而不反复重试
            max_attempts=1,
        )

    def schedule_auto_title(
        self,
        *,
        thread_id: str,
        owner_staff_id: str,
        first_user_message: str,
    ) -> asyncio.Task[None] | None:
        """非阻塞调度首轮后台标题提炼任务；已注入队列时异步入队，否则回退进程内执行。"""
        cleaned_input = first_user_message.strip()
        if not cleaned_input:
            return None

        if self._job_queue is not None:
            async def _enqueue_safely() -> None:
                try:
                    await self.enqueue_auto_title(
                        thread_id=thread_id,
                        owner_staff_id=owner_staff_id,
                        first_user_message=cleaned_input,
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.warning(
                        "Auto-title enqueue failed for thread %s (%s); keeping placeholder",
                        thread_id,
                        type(exc).__name__,
                    )

            task = asyncio.create_task(
                _enqueue_safely(),
                name=f"auto-title-enqueue-{thread_id}",
            )
        else:
            # 兼容无队列注入的离线单测与非 lifespan 调用路径
            task = asyncio.create_task(
                self._generate_and_persist(
                    thread_id=thread_id,
                    owner_staff_id=owner_staff_id,
                    first_user_message=cleaned_input,
                ),
                name=f"auto-title-{thread_id}",
            )

        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def drain_or_cancel(self) -> None:
        """在应用关闭阶段优雅取消并回收所有未完成的后台标题提炼任务。"""
        if not self._tasks:
            return
        pending = list(self._tasks)
        for task in pending:
            if not task.done():
                task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)

    async def _generate_and_persist(
        self,
        *,
        thread_id: str,
        owner_staff_id: str,
        first_user_message: str,
    ) -> None:
        try:
            # 严禁将原始手机号、身份证号、银行卡号或详细地址发往模型网关
            redacted = self._redactor.redact_text(first_user_message).strip()
            if not redacted:
                return
            snippet = redacted[:_MAX_INPUT_CHARS]

            deps = self._get_workflow_deps()
            request = GatewayRequest(
                tier=ModelTier.FAST,
                messages=[
                    GatewayMessage(role="system", content=_TITLE_SYSTEM_PROMPT),
                    GatewayMessage(
                        role="user",
                        content=f"请为以下首条工作空间消息生成 8-16 字中文标题：\n{snippet}",
                    ),
                ],
                max_tokens=64,
                temperature=0.2,
                metadata={
                    "entity_type": "ThreadTitle",
                    "thread_id": thread_id,
                },
            )
            response = await asyncio.wait_for(
                deps.model_gateway.invoke(request),
                timeout=self._timeout_seconds,
            )
            refined_title = sanitize_generated_title(response.content)
            if not refined_title:
                logger.debug("Auto-title skipped invalid output for thread %s", thread_id)
                return

            await self._write_back_if_unlocked(
                thread_id=thread_id,
                owner_staff_id=owner_staff_id,
                refined_title=refined_title,
            )
        except asyncio.CancelledError:
            raise
        except TimeoutError:
            logger.warning(
                "Auto-title timed out after %.1fs for thread %s; keeping placeholder",
                self._timeout_seconds,
                thread_id,
            )
        except Exception as exc:
            # 含 ProviderCallError、BudgetCircuitOpenError 等所有异常一律静默回退
            logger.warning(
                "Auto-title failed for thread %s (%s); keeping placeholder",
                thread_id,
                type(exc).__name__,
            )

    async def _write_back_if_unlocked(
        self,
        *,
        thread_id: str,
        owner_staff_id: str,
        refined_title: str,
    ) -> None:
        async with self._session_factory() as session, session.begin():
            locked_thread = (
                await session.execute(
                    select(WorkThread).where(WorkThread.id == thread_id).with_for_update()
                )
            ).scalar_one_or_none()
            if (
                locked_thread is None
                or locked_thread.category != "Copilot"
                or locked_thread.owner_staff_id != owner_staff_id
            ):
                logger.debug("Auto-title skipped missing or non-owned thread %s", thread_id)
                return

            view_state = (
                await session.execute(
                    select(StaffThreadState).where(
                        StaffThreadState.staff_id == owner_staff_id,
                        StaffThreadState.thread_id == thread_id,
                    )
                )
            ).scalar_one_or_none()
            if view_state is not None and (
                view_state.custom_title is not None or view_state.title_locked
            ):
                logger.debug(
                    "Auto-title discarded for thread %s because title is locked by staff %s",
                    thread_id,
                    owner_staff_id,
                )
                return

            locked_thread.title = refined_title
