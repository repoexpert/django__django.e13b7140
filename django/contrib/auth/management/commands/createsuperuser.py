"""
Management utility to create superusers.
"""
import getpass
import os
import sys

from django.contrib.auth import get_user_model
from django.contrib.auth.management import get_default_username
from django.contrib.auth.password_validation import validate_password
from django.core import exceptions
from django.core.management.base import BaseCommand, CommandError
from django.db import DEFAULT_DB_ALIAS
from django.utils.text import capfirst


class NotRunningInTTYException(Exception):
    pass


PASSWORD_FIELD = 'password'


class Command(BaseCommand):
    help = 'Used to create a superuser.'
    requires_migrations_checks = True
    stealth_options = ('stdin',)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.UserModel = get_user_model()
        self.username_field = self.UserModel._meta.get_field(self.UserModel.USERNAME_FIELD)

    def add_arguments(self, parser):
        parser.add_argument(
            '--%s' % self.UserModel.USERNAME_FIELD,
            help='Specifies the login for the superuser.',
        )
        parser.add_argument(
            '--noinput', '--no-input', action='store_false', dest='interactive',
            help=(
                'Tells Django to NOT prompt the user for input of any kind. '
                'You must use --%s with --noinput, along with an option for '
                'any other required field. Superusers created with --noinput will '
                'not be able to log in until they\'re given a valid password.' %
                self.UserModel.USERNAME_FIELD
            ),
        )
        parser.add_argument(
            '--database',
            default=DEFAULT_DB_ALIAS,
            help='Specifies the database to use. Default is "default".',
        )
        for field_name in self.UserModel.REQUIRED_FIELDS:
            field = self.UserModel._meta.get_field(field_name)
            if field.many_to_many:
                if field.remote_field.through and not field.remote_field.through._meta.auto_created:
                    raise CommandError(
                        "Required field '%s' specifies a many-to-many "
                        "relation through model, which is not supported."
                        % field_name
                    )
                else:
                    parser.add_argument(
                        '--%s' % field_name, action='append',
                        help=(
                            'Specifies the %s for the superuser. Can be used '
                            'multiple times.' % field_name,
                        ),
                    )
            else:
                parser.add_argument(
                    '--%s' % field_name,
                    help='Specifies the %s for the superuser.' % field_name,
                )

    def execute(self, *args, **options):
        self.stdin = options.get('stdin', sys.stdin)  # Used for testing
        return super().execute(*args, **options)

    def handle(self, *args, **options):
        username = options[self.UserModel.USERNAME_FIELD]
        database = options['database']
        user_data = {}
        # Same as user_data but with foreign keys as fake model instances
        # instead of raw IDs.
        fake_user_data = {}

        # Do quick and dirty validation if --noinput
        if not options['interactive']:
            if not username:
                raise CommandError("You must use --%s with --noinput." % self.UserModel.USERNAME_FIELD)
            user_data[self.UserModel.USERNAME_FIELD] = username
            for field_name in self.UserModel.REQUIRED_FIELDS:
                if options[field_name]:
                    field = self.UserModel._meta.get_field(field_name)
                    user_data[field_name] = field.clean(options[field_name], None)
                else:
                    raise CommandError("You must use --%s with --noinput." % field_name)
        else:
            # If not provided, create the user with an unusable password
            user_data[PASSWORD_FIELD] = None
            try:
                # Try to determine the current system user's username to use as a default.
                default_username = get_default_username()
            except Exception:
                # This will fail if the current user does not have a password entry.
                default_username = ''

            # Determine whether the default username is taken, so we don't display
            # it as an option.
            if default_username:
                try:
                    self.UserModel._default_manager.db_manager(database).get_by_natural_key(default_username)
                except self.UserModel.DoesNotExist:
                    pass
                else:
                    default_username = ''

            # Prompt for username
            if username is not None:
                username = username.strip()
                if not username:
                    self.stderr.write("Error: Blank usernames are not allowed.")
                    username = None
                else:
                    try:
                        self.UserModel._default_manager.db_manager(database).get_by_natural_key(username)
                    except self.UserModel.DoesNotExist:
                        pass
                    else:
                        self.stderr.write("Error: That username is already taken.")
                        username = None

            if hasattr(self.stdin, 'isatty') and not self.stdin.isatty():
                raise NotRunningInTTYException("Not running in a TTY")

            # Get a username
            verbose_field_name = self.username_field.verbose_name
            while username is None:
                input_msg = capfirst(verbose_field_name)
                if default_username:
                    input_msg += " (leave blank to use '%s')" % default_username
                input_msg += ': '
                username = input(input_msg)
                if default_username and username == '':
                    username = default_username
                if not username:
                    continue
                username = username.strip()
                if not username:
                    self.stderr.write("Error: Blank usernames are not allowed.")
                    username = None
                    continue
                try:
                    self.UserModel._default_manager.db_manager(database).get_by_natural_key(username)
                except self.UserModel.DoesNotExist:
                    pass
                else:
                    self.stderr.write("Error: That %s is already taken." % verbose_field_name)
                    username = None

            for field_name in self.UserModel.REQUIRED_FIELDS:
                field = self.UserModel._meta.get_field(field_name)
                user_data[field_name] = options[field_name]
                while user_data[field_name] is None:
                    message = capfirst(field.verbose_name) + ': '
                    input_value = input(message)
                    user_data[field_name] = input_value
                    try:
                        field.clean(user_data[field_name], None)
                    except exceptions.ValidationError as e:
                        self.stderr.write("Error: %s" % '; '.join(e.messages))
                        user_data[field_name] = None
                        continue
            user_data[self.UserModel.USERNAME_FIELD] = username

            # Prompt for a password if the model has one
            while PASSWORD_FIELD in user_data and user_data[PASSWORD_FIELD] is None:
                password = getpass.getpass()
                password2 = getpass.getpass('Password (again): ')
                if password != password2:
                    self.stderr.write("Error: Your passwords didn't match.")
                    continue
                if password.strip() == '':
                    self.stderr.write("Error: Blank passwords aren't allowed.")
                    continue
                try:
                    validate_password(password2)
                except exceptions.ValidationError as err:
                    self.stderr.write('\n'.join(err.messages))
                    response = input('Bypass password validation and create user anyway? [y/N]: ')
                    if response.lower() != 'y':
                        continue
                user_data[PASSWORD_FIELD] = password

        try:
            self.UserModel._default_manager.db_manager(database).create_superuser(**user_data)
            if options['verbosity'] >= 1:
                self.stdout.write("Superuser created successfully.")
        except KeyboardInterrupt:
            self.stderr.write('\nOperation cancelled.')
            sys.exit(1)
        except exceptions.ValidationError as e:
            raise CommandError('; '.join(e.messages))
        except NotRunningInTTYException:
            self.stdout.write(
                'Superuser creation skipped due to not running in a TTY. '
                'You can run `manage.py createsuperuser` in your project '
                'to create one manually.'
            )

    def get_input_data(self, field, message, default=None):
        """
        Override this method if you want to customize data inputs or
        validation exceptions.
        """
        raw_value = input(message)
        if default and raw_value == '':
            raw_value = default
        try:
            val = field.clean(raw_value, None)
        except exceptions.ValidationError as e:
            self.stderr.write("Error: %s" % '; '.join(e.messages))
            val = None

        return val

    def _get_input_message(self, field, default=None):
        return '%s%s%s: ' % (
            capfirst(field.verbose_name),
            " (leave blank to use '%s')" % default if default else '',
            ' (%s.%s)' % (
                field.remote_field.model._meta.object_name,
                field.m2m_target_field_name() if field.many_to_many else field.remote_field.field_name,
            ) if field.remote_field else '',
        )

    def _validate_username(self, username, verbose_field_name, database):
        """Validate username. If invalid, return a string error message."""
        if self.username_field.unique:
            try:
                self.UserModel._default_manager.db_manager(database).get_by_natural_key(username)
            except self.UserModel.DoesNotExist:
                pass
            else:
                return 'Error: That %s is already taken.' % verbose_field_name
        if not username:
            return '%s cannot be blank.' % capfirst(verbose_field_name)
        try:
            self.username_field.clean(username, None)
        except exceptions.ValidationError as e:
            return '; '.join(e.messages)