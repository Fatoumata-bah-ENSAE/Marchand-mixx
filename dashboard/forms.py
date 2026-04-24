from django import forms
from django.contrib.auth.models import User
from django.contrib.auth.forms import UserCreationForm

from .models import UserProfile


class UserCreateForm(UserCreationForm):
    first_name = forms.CharField(max_length=50,  required=True,  label='Prenom')
    last_name  = forms.CharField(max_length=50,  required=True,  label='Nom')
    email      = forms.EmailField(required=False, label='Email')
    is_staff   = forms.BooleanField(required=False, label='Administrateur (voit tout)')
    can_edit   = forms.BooleanField(required=False, label='Peut modifier les donnees')

    class Meta:
        model  = User
        fields = ['username', 'first_name', 'last_name', 'email',
                  'password1', 'password2', 'is_staff']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            if name in ('is_staff', 'can_edit'):
                field.widget.attrs.update({'class': 'form-check-input'})
            else:
                field.widget.attrs.update({'class': 'form-control'})

    def save(self, commit=True):
        user = super().save(commit=commit)
        if commit:
            profile, _ = UserProfile.objects.get_or_create(user=user)
            profile.can_edit = self.cleaned_data.get('can_edit', False)
            profile.save()
        return user


class UserEditForm(forms.ModelForm):
    first_name   = forms.CharField(max_length=50,  required=True,  label='Prenom')
    last_name    = forms.CharField(max_length=50,  required=True,  label='Nom')
    email        = forms.EmailField(required=False, label='Email')
    is_staff     = forms.BooleanField(required=False, label='Administrateur')
    can_edit     = forms.BooleanField(required=False, label='Peut modifier les donnees')
    new_password = forms.CharField(
        widget=forms.PasswordInput, required=False, label='Nouveau mot de passe',
        help_text='Laisser vide pour conserver l\'actuel.'
    )

    class Meta:
        model  = User
        fields = ['username', 'first_name', 'last_name', 'email', 'is_staff']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Pre-remplir can_edit depuis le profil
        if self.instance and self.instance.pk:
            try:
                self.fields['can_edit'].initial = self.instance.profile.can_edit
            except UserProfile.DoesNotExist:
                pass
        for name, field in self.fields.items():
            if name in ('is_staff', 'can_edit'):
                field.widget.attrs.update({'class': 'form-check-input'})
            else:
                field.widget.attrs.update({'class': 'form-control'})

    def save(self, commit=True):
        user = super().save(commit=False)
        pwd  = self.cleaned_data.get('new_password')
        if pwd:
            user.set_password(pwd)
        if commit:
            user.save()
            profile, _ = UserProfile.objects.get_or_create(user=user)
            profile.can_edit = self.cleaned_data.get('can_edit', False)
            profile.save()
        return user
