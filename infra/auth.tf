variable "basic_auth_sha256" {
  description = "SHA-256 digest of Basic authentication header"
  type        = string
  sensitive   = true

  validation {
    condition     = can(regex("^[0-9a-f]{64}$", var.basic_auth_sha256))
    error_message = "A valid SHA-256 digest is required."
  }
}

resource "aws_cloudfront_function" "basic_auth" {
  name    = "portfolio-demo-basic-auth"
  runtime = "cloudfront-js-2.0"
  comment = "APEX Tracker viewer authentication"
  publish = true

  code = <<-JS
    var crypto = require('crypto');

    function handler(event) {
        var request = event.request;
        var auth = request.headers.authorization;
        var expected = "${var.basic_auth_sha256}";

        if (auth && auth.value && !auth.multiValue) {
            var actual = crypto.createHash('sha256')
                .update(auth.value)
                .digest('hex');

            var diff = 0;
            for (var i = 0; i < 64; i++) {
                diff |= actual.charCodeAt(i) ^ expected.charCodeAt(i);
            }

            if (diff === 0) {
                delete request.headers.authorization;
                return request;
            }
        }

        return {
            statusCode: 401,
            statusDescription: 'Unauthorized',
            headers: {
                'www-authenticate': {
                    value: 'Basic realm="APEX Tracker"'
                },
                'cache-control': {
                    value: 'no-store'
                }
            }
        };
    }
  JS
}