import json

from django.db.models import Count, Exists, OuterRef, Q
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers, status, viewsets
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
from .models import Message, MessageRecipient

PEOPLE_LIMIT = 20
EXCERPT = 160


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
    reply_to = serializers.IntegerField(required=False, allow_null=True, default=None)
    subject = serializers.CharField(max_length=150)
    body = serializers.CharField(max_length=10000)
    file = serializers.FileField(required=False, allow_null=True, default=None)

    def validate_file(self, file):
        return check_coursework_file(file)

    def validate(self, attrs):
        if not attrs["to"] and attrs["reply_to"] is None:
            raise serializers.ValidationError({"to": [_("Choose who to write to.")]})
        return attrs


class MessageSerializer(serializers.ModelSerializer):
    sender = serializers.SerializerMethodField()
    audiences = AudienceSerializer(many=True, read_only=True)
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
            "is_mine",
            "read",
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
    """The whole conversation, oldest first."""

    id = serializers.IntegerField()
    subject = serializers.CharField()
    messages = ThreadMessageSerializer(many=True)


class UnreadMessagesSerializer(serializers.Serializer):
    unread = serializers.IntegerField()


class MessageViewSet(viewsets.GenericViewSet):
    """The internal mailbox. Nobody reads a message they neither sent nor received: not even the Director."""

    queryset = Message.objects.all()
    serializer_class = MessageSerializer
    permission_classes = [IsAuthenticated, HasSchoolPermission]
    parser_classes = [JSONParser, MultiPartParser, FormParser]
    required_permissions = {"*": ["messages.send"]}
    student_access = frozenset({"*"})
    throttle_scope = "posting"
    search_fields = ["subject", "body", "sender__first_name", "sender__last_name"]

    def get_throttles(self):
        return [ScopedRateThrottle()] if self.action == "create" else []

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Message.objects.none()
        mine = MessageRecipient.objects.filter(
            message=OuterRef("pk"), user=self.request.user, deleted_at__isnull=True
        )
        return services.visible_messages(self.request).annotate(
            in_inbox=Exists(mine),
            unread=Exists(mine.filter(read_at__isnull=True)),
            received=Count("recipients", distinct=True),
            opened=Count("recipients", filter=Q(recipients__read_at__isnull=False), distinct=True),
        )

    def _context(self, messages):
        people = describe(self.request.school, [m.sender_id for m in messages])
        return {**self.get_serializer_context(), "people": people}

    @extend_schema(
        parameters=[OpenApiParameter("box", OpenApiTypes.STR, enum=["inbox", "sent"], default="inbox")],
        responses=MessageSerializer(many=True),
    )
    def list(self, request):
        queryset = self.filter_queryset(self.get_queryset()).order_by("-created_at", "-id")
        if request.query_params.get("box") == "sent":
            queryset = queryset.filter(sender=request.user)
        else:
            queryset = queryset.filter(in_inbox=True)
            if request.query_params.get("unread") in ("1", "true"):
                queryset = queryset.filter(unread=True)
        page = self.paginate_queryset(queryset)
        return self.get_paginated_response(
            MessageSerializer(page, many=True, context=self._context(page)).data
        )

    def _conversation(self, message, status_code=status.HTTP_200_OK):
        root = message.thread_id or message.pk
        messages = list(
            self.get_queryset().filter(Q(pk=root) | Q(thread=root)).order_by("created_at", "id")[:200]
        )
        data = {"id": message.pk, "subject": message.subject, "messages": messages}
        return Response(
            MessageDetailSerializer(data, context=self._context(messages)).data, status=status_code
        )

    @extend_schema(responses=MessageDetailSerializer)
    def retrieve(self, request, pk=None):
        """The conversation this message belongs to. Opening it marks it as read."""
        message = self.get_object()
        response = self._conversation(message)
        root = message.thread_id or message.pk
        MessageRecipient.objects.filter(
            Q(message=root) | Q(message__thread=root), user=request.user, read_at__isnull=True
        ).update(read_at=timezone.now())
        return response

    @extend_schema(
        request={"application/json": ComposeSerializer, "multipart/form-data": ComposeSerializer},
        responses={201: MessageDetailSerializer},
    )
    def create(self, request):
        serializer = ComposeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        reply_to = None
        if data["reply_to"] is not None:
            reply_to = services.visible_messages(request).filter(pk=data["reply_to"]).first()
            if reply_to is None:
                raise serializers.ValidationError({"reply_to": [_("This message no longer exists.")]})
        message = services.send(
            request,
            subject=data["subject"],
            body=data["body"],
            audiences=data["to"],
            reply_to=reply_to,
            file=data["file"],
        )
        return self._conversation(message, status.HTTP_201_CREATED)

    @extend_schema(responses={204: None})
    def destroy(self, request, pk=None):
        """Remove it from one's own mailbox. The other side keeps its copy."""
        message, now = self.get_object(), timezone.now()
        if message.sender_id == request.user.pk:
            Message.objects.filter(pk=message.pk).update(sender_deleted_at=now)
        MessageRecipient.objects.filter(message=message, user=request.user).update(deleted_at=now)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(responses={(200, "application/octet-stream"): bytes})
    @action(detail=True, methods=["get"])
    def file(self, request, pk=None):
        return attachment_response(self.get_object())

    @extend_schema(responses=UnreadMessagesSerializer)
    @action(detail=False, methods=["get"], url_path="unread-count")
    def unread_count(self, request):
        count = MessageRecipient.objects.filter(
            message__school=request.school, user=request.user, read_at__isnull=True, deleted_at__isnull=True
        ).count()
        return Response({"unread": count})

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
