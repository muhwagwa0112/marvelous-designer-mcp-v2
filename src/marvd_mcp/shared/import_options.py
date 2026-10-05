"""MD 2026.1 FBX import descriptors, shared by native probing and profile compilation."""

# Values must be observed on the actual native DTO before these fields are used.
# Joint animation is distinct from garment cache export and the old bCreateAnimation.
FBX_IMPORT_FIELD_TYPES = {
    'ImportObjectType': 'int',
    'bAdd': 'bool',
    'bMoveGarment': 'bool',
    'bAddArrangementPoints': 'bool',
    'bCreateAvatarJointAnimation': 'bool',
    'bCreateAvatarCacheAnimation': 'bool',
    'bCreateAvatarBlendShapeAnimation': 'bool',
}

# Documented optional descriptors. Probe by reading the actual constructed DTO;
# an absent descriptor must remain an AttributeError observation, not a default.
OPTIONAL_IMPORT_FIELD_TYPES = {
    'bAutoTranslate': 'bool',
    'bAutoCreateFittingSuit': 'bool',
}
