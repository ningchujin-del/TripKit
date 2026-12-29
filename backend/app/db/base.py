"""Register active ORM models for create_all and schema maintenance."""
from app.db.session import Base  # noqa: F401
from app.models.user import User, RefreshToken  # noqa: F401
from app.models.role import Role, user_roles  # noqa: F401
from app.models.permission import Permission, role_permissions  # noqa: F401
from app.models.destination import Destination  # noqa: F401
from app.models.attraction import Attraction  # noqa: F401
from app.models.agent_run import AgentRun, AgentExecutionLog, AgentRunEvent  # noqa: F401
from app.models.agent_memory import AgentPreferenceMemory, TravelSpecialistMemory  # noqa: F401
from app.models.audit_log import AuditLog  # noqa: F401
from app.models.access import UserScope, GuideDocument, SystemSetting, PersonalData, LocalContent  # noqa: F401
from app.models.community import DestinationSearch, GuideProfile, GuideView, GuideLike, GuideComment  # noqa: F401
from app.models.deletion import DeletionRequest  # noqa: F401
from app.models.region import CityRegion  # noqa: F401
from app.models.knowledge import KnowledgeSource, KnowledgeChunk, KnowledgeImage  # noqa: F401
from app.models.tourism_behavior import TourismBehavior  # noqa: F401
from app.models.scenic_evidence import ToolScenicEvidence  # noqa: F401
from app.models.admin_agent import AdminAgentConversation, AdminAgentRun  # noqa: F401
from app.models.tourist_contribution import TouristContribution  # noqa: F401
