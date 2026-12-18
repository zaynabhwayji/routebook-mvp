"""
Errors raised by the domain services.

Views turn them into HTTP responses in one place (see views.service_error_response):

    ServiceValidationError -> 400  bad input (blank, zero, negative, wrong type)
    ServicePermissionError -> 403  the user's role does not allow the action
    ServiceConflict        -> 409  the request clashes with the current state
                                   (closed day, already loaded with another quantity)
"""


class ServiceError(Exception):
    status_code = 400

    def __init__(self, message):
        super().__init__(message)
        self.message = message


class ServiceValidationError(ServiceError):
    status_code = 400


class ServicePermissionError(ServiceError):
    status_code = 403


class ServiceConflict(ServiceError):
    status_code = 409
