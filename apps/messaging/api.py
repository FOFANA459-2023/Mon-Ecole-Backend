import json

from django.db.models import Count, Exists, OuterRef, Q
from django.utils.translation import gettext_lazy as _
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from apps.core.permissions import HasSchoolPermission
from apps.learning.api import attachment_response
from apps.learning.serializers import PersonSerializer, check_coursework_file
from apps.people.directory import describe, person

from . import services
from .models import Message, MessageDraft

PEOPLE_LIMIT = 20
EXCERPT = 160
MAX_DRAFTS = 100


class AudienceSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=services.KINDS)
    id = serializers.IntegerField(allow_null=True, required=False, default=None)
    label = serializers.CharField(read_only=True)  # type: ignore[assignment]


class AudienceOptionSerializer(AudienceSerializer):
    count = serializers.IntegerField()


class AudienceListField(serializers.ListField):
    """The recipients, as a list — or as its JSON text when a file comes with the message (multipart)."""

    child = AudienceSerializer()

    def get_value(self, dictionary):
        value = dictionary.get(self.field_name, serializers.empty)
        return value if value is not serializers.empty else super().get_value(dictionary)

    def to_internal_value(self, data):
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except ValueError:
                raise serializers.ValidationError(_("Choose who to write to.")) from None
        return super().to_internal_value(data)


class ComposeSerializer(serializers.Serializer):
    to = AudienceListField(required=False, default=list, max_length=150)
    cc = AudienceListField(required=False, default=list, max_length=150)
    reply_to = serializers.IntegerField(required=False, allow_null=True, default=None)
    # Sends that message's file along, unless another file is joined.
    forward_of = serializers.IntegerField(required=False, allow_null=True, default=None)
    draft = serializers.IntegerField(required=False, allow_null=True, default=None)
    subject = serializers.CharField(max_length=150)
    body = serializers.CharField(max_length=10000)
    file = serializers.FileField(required=False, allow_null=True, default=None)

    def validate_file(self, file):
        return check_coursework_file(file)

    def validate(self, attrs):
        if not attrs["to"] and attrs["reply_to"] is None:
            raise serializers.ValidationError({"to": [_("Choose who to write to.")]})
        return attrs


FOLDERS = [services.INBOX, services.SENT, services.ARCHIVE, services.DELETED]


class MessageSerializer(serializers.ModelSerializer):
    sender = serializers.SerializerMethodField()
    audiences = AudienceSerializer(many=True, read_only=True)
    cc = AudienceSerializer(many=True, read_only=True)
    flagged = serializers.SerializerMethodField()
    folder = serializers.SerializerMethodField()
    excerpt = serializers.SerializerMethodField()
    is_mine = serializers.SerializerMethodField()
    read = serializers.SerializerMethodField()
    recipients_count = serializers.SerializerMethodField()
    read_count = serializers.SerializerMethodField()

    class Meta:
        model = Message
        fields = [
            "id",
            "subject",
            "excerpt",
            "sender",
            "audiences",
            "cc",
            "is_mine",
            "folder",
            "read",
            "flagged",
            "recipients_count",
            "read_count",
            "attachment_name",
            "created_at",
        ]

    def _mine(self, obj) -> bool:
        return obj.sender_id == self.context["request"].user.pk

    @extend_schema_field(PersonSerializer)
    def get_sender(self, obj) -> dict:
        return person(self.context.get("people", {}), obj.sender_id)

    def get_excerpt(self, obj) -> str:
        text = " ".join(obj.body.split())
        return text if len(text) <= EXCERPT else text[: EXCERPT - 1] + "…"

    def get_is_mine(self, obj) -> bool:
        return self._mine(obj)

    def get_read(self, obj) -> bool:
        return self._mine(obj) or not getattr(obj, "unread", False)

    def get_flagged(self, obj) -> bool:
        return getattr(obj, "is_flagged", False)

    @extend_schema_field(serializers.ChoiceField(choices=FOLDERS))
    def get_folder(self, obj) -> str:
        if self._mine(obj):
            return services.DELETED if obj.sender_deleted_at else services.SENT
        if getattr(obj, "is_deleted", False):
            return services.DELETED
        return services.ARCHIVE if getattr(obj, "is_archived", False) else services.INBOX

    # How many received and opened it: the sender's business only.
    @extend_schema_field(serializers.IntegerField(allow_null=True))
    def get_recipients_count(self, obj) -> int | None:
        return getattr(obj, "received", None) if self._mine(obj) else None

    @extend_schema_field(serializers.IntegerField(allow_null=True))
    def get_read_count(self, obj) -> int | None:
        return getattr(obj, "opened", None) if self._mine(obj) else None


class ThreadMessageSerializer(MessageSerializer):
    class Meta(MessageSerializer.Meta):
        fields = [*MessageSerializer.Meta.fields, "body"]


class MessageDetailSerializer(serializers.Serializer):
    """The message, and the conversation it belongs to, oldest first."""

    id = serializers.IntegerField()
    subject = serializers.CharField()
    messages = ThreadMessageSerializer(many=True)


class UnreadMessagesSerializer(serializers.Serializer):
    unread = serializers.IntegerField()


class FolderCountsSerializer(UnreadMessagesSerializer):
    drafts = serializers.IntegerField()


class MailActionSerializer(serializers.Serializer):
    ids = serializers.ListField(child=serializers.IntegerField(), min_length=1, max_length=200)
    action = serializers.ChoiceField(choices=services.ACTIONS)


class ReplyAllSerializer(serializers.Serializer):
    to = AudienceSerializer(many=True)
    cc = AudienceSerializer(many=True)


class DraftAudienceSerializer(AudienceSerializer):
    """As the author picked it. Sending checks it again: a draft gives no right to write to anyone."""

    label = serializers.CharField(allow_blank=True, max_length=200, default="")


class DraftSerializer(serializers.ModelSerializer):
    to = DraftAudienceSerializer(many=True, required=False)
    cc = DraftAudienceSerializer(many=True, required=False)
    origin = serializers.PrimaryKeyRelatedField(
        queryset=Message.objects.none(), allow_null=True, required=False
    )

    class Meta:
        model = MessageDraft
        fields = ["id", "mode", "origin", "to", "cc", "subject", "body", "updated_at"]
        read_only_fields = ["id", "updated_at"]

    def get_fields(self):
        fields = super().get_fields()
        request = self.context.get("request")
        if request is not None and getattr(request, "school", None) is not None:
            fields["origin"].queryset = services.visible_messages(request)
        return fields

    def create(self, validated_data):
        return MessageDraft.objects.create(**validated_data)

    def update(self, instance, validated_data):
        for name, value in validated_data.items():
            setattr(instance, name, value)
        instance.save()
        return instance


class MessageViewSet(viewsets.GenericViewSet):
    """The internal mailbox. Nobody reads a message they neither sent nor received: not even the Director."""

    queryset = Message.objects.all()
    serializer_class = MessageSerializer
    permission_classes = [IsAuthenticated, HasSchoolPermission]
    parser_classes = [JSONParser, MultiPartParser, FormParser]
    required_permissions = {"*": ["messages.send"]}
    student_access = frozenset({"*"})
    throttle_scope = "posting"
    filter_backends: list = []

    def get_throttles(self):
        return [ScopedRateThrottle()] if self.action == "create" else []

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Message.objects.none()
        mine = services.received(self.request).filter(message=OuterRef("pk"))
        return services.visible_messages(self.request).annotate(
            unread=Exists(mine.filter(read_at__isnull=True)),
            is_flagged=Exists(mine.filter(flagged=True)),
            is_archived=Exists(mine.filter(archived_at__isnull=False)),
            is_deleted=Exists(mine.filter(deleted_at__isnull=False)),
            received=Count("recipients", distinct=True),
            opened=Count("recipients", filter=Q(recipients__read_at__isnull=False), distinct=True),
        )

    def _context(self, messages):
        people = describe(self.request.school, [m.sender_id for m in messages])
        return {**self.get_serializer_context(), "people": people}

    @extend_schema(
        parameters=[
            OpenApiParameter("box", OpenApiTypes.STR, enum=services.BOXES, default=services.INBOX),
            OpenApiParameter("show", OpenApiTypes.STR, enum=["unread", "flagged", "files"]),
            OpenApiParameter("search", OpenApiTypes.STR),
        ],
        responses=MessageSerializer(many=True),
    )
    def list(self, request):
        params = request.query_params
        queryset = services.in_box(request, self.get_queryset(), params.get("box", services.INBOX))
        queryset = services.search(request, queryset, params.get("search", "")).order_by("-created_at", "-id")
        match params.get("show"):
            case "unread":
                queryset = queryset.filter(unread=True)
            case "flagged":
                queryset = queryset.filter(is_flagged=True)
            case "files":
                queryset = queryset.exclude(attachment="")
        page = self.paginate_queryset(queryset)
        return self.get_paginated_response(
            MessageSerializer(page, many=True, context=self._context(page)).data
        )

    def _conversation(self, message, status_code=status.HTTP_200_OK):
        root = message.thread_id or message.pk
        thread = services.in_box(self.request, self.get_queryset(), services.ALL).filter(
            Q(pk=root) | Q(thread=root)
        )
        # The message itself even when it is in "Deleted", the rest of the conversation only when it is not.
        pks = {message.pk, *thread.order_by("-created_at").values_list("pk", flat=True)[:200]}
        messages = list(self.get_queryset().filter(pk__in=pks).order_by("created_at", "id"))
        data = {"id": message.pk, "subject": message.subject, "messages": messages}
        return Response(
            MessageDetailSerializer(data, context=self._context(messages)).data, status=status_code
        )

    @extend_schema(responses=MessageDetailSerializer)
    def retrieve(self, request, pk=None):
        """The message and its conversation. Reading it here does not mark it as read: `actions/` does."""
        return self._conversation(self.get_object())

    @extend_schema(
        request={"application/json": ComposeSerializer, "multipart/form-data": ComposeSerializer},
        responses={201: MessageDetailSerializer},
    )
    def create(self, request):
        serializer = ComposeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        origins: dict[str, Message | None] = {"reply_to": None, "forward_of": None}
        for field in origins:
            if data[field] is not None:
                origins[field] = services.visible_messages(request).filter(pk=data[field]).first()
                if origins[field] is None:
                    raise serializers.ValidationError({field: [_("This message no longer exists.")]})
        message = services.send(
            request,
            subject=data["subject"],
            body=data["body"],
            audiences=data["to"],
            cc=data["cc"],
            reply_to=origins["reply_to"],
            forward_of=origins["forward_of"],
            file=data["file"],
            draft=data["draft"],
        )
        return self._conversation(message, status.HTTP_201_CREATED)

    @extend_schema(responses={204: None})
    def destroy(self, request, pk=None):
        """Move it to one's own "Deleted" folder. The other side keeps its copy."""
        services.act(request, [self.get_object().pk], "delete")
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(request=MailActionSerializer, responses={204: None})
    @action(detail=False, methods=["post"])
    def actions(self, request):
        """Sort messages of one's own mailbox: ids that are not in it are left alone."""
        serializer = MailActionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.act(request, serializer.validated_data["ids"], serializer.validated_data["action"])
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(request=None, responses={204: None})
    @action(detail=False, methods=["post"], url_path="empty-deleted")
    def empty_deleted(self, request):
        services.empty_deleted(request)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(responses=FolderCountsSerializer)
    @action(detail=False, methods=["get"])
    def folders(self, request):
        counts = {"unread": services.unread_in_inbox(request), "drafts": services.drafts(request).count()}
        return Response(counts)

    @extend_schema(responses=ReplyAllSerializer)
    @action(detail=True, methods=["get"], url_path="reply-all")
    def reply_all(self, request, pk=None):
        """Who "Reply all" would go to."""
        return Response(ReplyAllSerializer(services.reply_all(request, self.get_object())).data)

    @extend_schema(responses={(200, "application/octet-stream"): bytes})
    @action(detail=True, methods=["get"])
    def file(self, request, pk=None):
        return attachment_response(self.get_object())

    @extend_schema(responses=UnreadMessagesSerializer)
    @action(detail=False, methods=["get"], url_path="unread-count")
    def unread_count(self, request):
        return Response({"unread": services.unread_in_inbox(request)})

    @extend_schema(responses=AudienceOptionSerializer(many=True))
    @action(detail=False, methods=["get"], pagination_class=None, filter_backends=[])
    def audiences(self, request):
        """The groups one may write to."""
        return Response(AudienceOptionSerializer(services.allowed_audiences(request), many=True).data)

    @extend_schema(
        parameters=[OpenApiParameter("q", OpenApiTypes.STR)], responses=PersonSerializer(many=True)
    )
    @action(detail=False, methods=["get"], pagination_class=None, filter_backends=[])
    def people(self, request):
        """Find someone to write to, by name, or by id (`ids=3,8`: a "write to the teacher" button)."""
        users = services.reachable_people(request)
        ids = [int(i) for i in request.query_params.get("ids", "").split(",") if i.isdigit()]
        if ids:
            users = users.filter(pk__in=ids[:PEOPLE_LIMIT])
        for word in request.query_params.get("q", "").replace("\x00", "").split()[:4]:
            users = users.filter(Q(first_name__icontains=word) | Q(last_name__icontains=word))
        found = list(users[:PEOPLE_LIMIT].values_list("pk", flat=True))
        people = describe(request.school, found)
        return Response(PersonSerializer([people[pk] for pk in found], many=True).data)


class DraftViewSet(
    mixins.ListModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """Messages being written. Only their author ever sees them."""

    queryset = MessageDraft.objects.all()
    serializer_class = DraftSerializer
    permission_classes = [IsAuthenticated, HasSchoolPermission]
    required_permissions = {"*": ["messages.send"]}
    student_access = frozenset({"*"})
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]
    filter_backends: list = []

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return MessageDraft.objects.none()
        return services.drafts(self.request)

    def perform_create(self, serializer):
        serializer.save(user=self.request.user, school=self.request.school)
        # A bound, so that nobody fills the database by leaving messages unfinished.
        old = services.drafts(self.request).values_list("pk", flat=True)[MAX_DRAFTS:]
        services.drafts(self.request).filter(pk__in=list(old)).delete()
